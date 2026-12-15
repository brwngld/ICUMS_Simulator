"""Cargo Tracking: the training manifests and BLs instructors make, and the stages a BL goes through.

Instructors record each stage in order (instructor_portal/cargo.py); students
search a BL in the simulator's Cargo Tracking. The header dates on that page
come from the stages, so nobody types them. Stages that belong to other
platforms (BOE receipt and release, gate out after release) come later.
"""

from dataclasses import dataclass

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone


@dataclass(frozen=True)
class Stage:
    number: int
    name: str
    # Where it happens: the BL's terminal or its place of delivery.
    place: str
    carry_type: str = ""
    # The header date it sets on the Cargo Tracking page, if any.
    date_key: str = ""


STAGES = tuple(Stage(number, *stage) for number, stage in enumerate((
    ("Manifest Submitted", "terminal", "", "manifest_submitted"),
    ("Manifest Approved", "terminal", "", "manifest_approved"),
    ("Discharge Declaration Submitted", "terminal", "", "discharge_submitted"),
    ("Discharge Declaration Confirmed", "terminal", "", "discharge_confirmed"),
    ("Discharge Declaration Approved", "terminal", "", "discharge_approved"),
    ("Tally Submitted", "terminal"),
    ("Tally Approved", "terminal", "", "arrived"),
    ("Gate Out Confirm", "terminal", "[56] ICD Transfer"),
    ("Auto Carry In Report Approved", "delivery", "[11] ICD Transfer Declaration"),
    ("Gate In Confirm", "delivery", "[11] ICD Transfer Declaration"),
), start=1))
HEADER_DATES = (
    ("Manifest Submission Date", "manifest_submitted"), ("Manifest Approval Date", "manifest_approved"),
    ("Discharge Declaration Submission Date", "discharge_submitted"), ("Discharge Declaration Confirmation Date", "discharge_confirmed"),
    ("Discharge Declaration Approval Date", "discharge_approved"), ("Actual Date of Arrival", "arrived"),
)


class CargoError(Exception):
    """The change cannot be made; the message is shown to the instructor."""


def next_number(prefix, taken, width):
    """The next free ``prefix`` + sequence number, e.g. 26TRN000034."""
    numbers = [number[len(prefix):] for number in taken if number.startswith(prefix)]
    last = max((int(number) for number in numbers if number.isdigit()), default=0)
    return f"{prefix}{last + 1:0{width}d}"


def save_with_number(instance, field, make_number):
    """Save, generating the number when it was left blank; a clash with another instructor's save is retried."""
    typed = bool(getattr(instance, field))
    for _ in range(5):
        if not typed:
            setattr(instance, field, make_number())
        try:
            with transaction.atomic():
                instance.save()
            return instance
        except IntegrityError:
            if typed:
                raise CargoError("This number is already used.")
    raise CargoError("No free number was found. Try again.")


def manifest_number(manifest):
    from .models import CargoManifest

    prefix = f"{timezone.localdate():%y}{manifest.carrier_code}"
    return next_number(prefix, CargoManifest.objects.filter(number__startswith=prefix).values_list("number", flat=True), 6)


def bl_number(bl):
    from .models import CargoBl

    prefix = f"{bl.manifest.carrier_code}U{timezone.localdate():%y}"
    return next_number(prefix, CargoBl.objects.filter(number__startswith=prefix).values_list("number", flat=True), 6)


def add_bl(bl):
    """Give a new BL the next sequence on its manifest, and a number if none was typed."""
    from .models import CargoBl

    with transaction.atomic():
        type(bl.manifest).objects.select_for_update().get(pk=bl.manifest_id)
        bl.sequence = (CargoBl.objects.filter(manifest_id=bl.manifest_id).order_by("-sequence").values_list("sequence", flat=True).first() or 0) + 1
        return save_with_number(bl, "number", lambda: bl_number(bl))


def record_stage(bl_id, user, number, at=None):
    """Record the BL's next stage. ``number`` is the stage the page showed, so a second click records nothing."""
    from .models import CargoBl, CargoTrackingEvent

    with transaction.atomic():
        bl = CargoBl.objects.select_for_update().get(pk=bl_id)
        last = bl.events.order_by("-stage").first()
        expected = (last.stage if last else 0) + 1
        if number != expected or expected > len(STAGES):
            raise CargoError("This stage was already recorded. The page now shows where the BL is.")
        at = at or timezone.now()
        if last and at < last.at:
            raise CargoError(f"The date and time cannot be before {STAGES[last.stage - 1].name}.")
        if at > timezone.now():
            raise CargoError("The date and time cannot be in the future.")
        return CargoTrackingEvent.objects.create(bl=bl, stage=number, at=at, recorded_by=user)


def undo_stage(bl_id, number):
    """Remove the BL's latest stage, if it is still ``number``."""
    from .models import CargoBl

    with transaction.atomic():
        bl = CargoBl.objects.select_for_update().get(pk=bl_id)
        last = bl.events.order_by("-stage").first()
        if not last or last.stage != number:
            raise CargoError("That is no longer the latest stage. The page now shows where the BL is.")
        last.delete()


def visible_bls(user):
    """The BLs a person may look up: all for administrators, an instructor's own, a student's instructors'."""
    from onboarding.models import Enrolment

    from .models import CargoBl

    rows = CargoBl.objects.select_related("manifest")
    if user.is_superuser or user.groups.filter(name="Administrator").exists():
        return rows
    instructors = Enrolment.objects.filter(student=user).order_by().values("enrolled_by")
    return rows.filter(Q(manifest__created_by=user) | Q(manifest__created_by__in=instructors))


def tracking(bl):
    """What the Cargo Tracking page shows for a BL."""
    events = list(bl.events.all())
    place = {"terminal": (bl.terminal_code, bl.terminal_name), "delivery": (bl.delivery_code, bl.delivery_name)}
    rows, dates = [], {}
    for event in events:
        stage = STAGES[event.stage - 1]
        code, name = place[stage.place]
        rows.append({"number": event.stage, "status": stage.name, "at": event.at, "code": code, "name": name,
                     "carry_type": stage.carry_type, "carry_date": event.at if stage.carry_type else None})
        if stage.date_key:
            dates[stage.date_key] = event.at
    latest = rows[-1] if rows else None
    return {
        "rows": rows[::-1],
        "current_status": latest["status"] if latest else "",
        "last_location": latest["name"] if latest else "",
        "dates": [(label, dates.get(key)) for label, key in HEADER_DATES],
    }
