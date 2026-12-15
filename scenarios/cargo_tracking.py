"""Cargo Tracking: the training manifests and BLs instructors make, and the stages they go through.

Instructors record each stage in order (instructor_portal/cargo.py); students
search a BL in the simulator's Cargo Tracking. A manifest's stages belong to
the vessel and give every BL on it the manifest and discharge dates; a BL's
own stages make its Tracking List. A master BL is submitted by the shipping
line first; a house BL (the consignment split between owners) follows it.
Stages that depend on the terminal, or belong to other platforms (UCL, BOE
receipt and release, gate out after release), come later.

How the fields line up with the BOE's BL/AWB tab, for when they are joined:
Customs Office = Entry/Exit Office, Port of Discharge = Place of Landing,
Place of Delivery = Location of Goods, Package = Total Package, and the
UCR's Regime = Cargo Type.
"""

import functools
import re
from dataclasses import dataclass

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone


@dataclass(frozen=True)
class Stage:
    number: int
    name: str
    # Where it happens: "" (no place), the BL's "terminal" or its place of "delivery".
    place: str = ""
    carry_type: str = ""
    # Only a BL with a master BL goes through it.
    house: bool = False
    # Rows for the master BL show the master's packages and weight.
    master: bool = False


def _numbered(*stages):
    return tuple(Stage(number, *stage) for number, stage in enumerate(stages, start=1))


MANIFEST_STAGES = _numbered(
    ("Manifest Submission Date",), ("Manifest Approval Date",), ("Discharge Declaration Submission Date",),
    ("Discharge Declaration Confirmation Date",), ("Discharge Declaration Approval Date",),
)
STAGES = _numbered(
    ("BL Submitted(Master)", "", "", False, True),
    ("BL Approved(Master)", "", "", False, True),
    ("BL Submitted(House)", "", "", True),
    ("BL Approved(House)", "", "", True),
    ("Tally Submitted", "terminal"),
    ("Tally Approved", "terminal"),
    ("Gate Out Confirm", "terminal", "[56] ICD Transfer"),
    ("Auto Carry In Report Approved", "delivery", "[11] ICD Transfer Declaration"),
    ("Gate In Confirm", "delivery", "[11] ICD Transfer Declaration"),
)
ARRIVAL_STAGE = 6  # Tally Approved gives the Actual Date of Arrival.
CONTAINER_NUMBER = re.compile(r"[A-Z]{4}\d{7}")
VIN = re.compile(r"[A-Z0-9]{5,30}")


@functools.cache
def container_sizes():
    """The ICUMS container sizes, from the BOE's list (static/js/boe-container-codes.js)."""
    text = (settings.BASE_DIR / "static" / "js" / "boe-container-codes.js").read_text(encoding="utf-8")
    match = re.search(r"boeContainerSizes = `([^`]*)`", text)
    return frozenset(match.group(1).split()) if match else frozenset()


def clean_units(packing_type, containers, vins):
    """Check a BL's containers and VINs for its packing type; returns (containers, vins, errors)."""
    from .models import CargoBl

    kinds = CargoBl.PackingType
    errors = []
    text = lambda value: str(value or "").strip().upper()
    rows = [row for row in containers if isinstance(row, dict)] if isinstance(containers, list) else []
    vins = [text(vin) for vin in vins if text(vin)] if isinstance(vins, list) else []
    clean_rows, seen_vins = [], []
    if packing_type in (kinds.CONTAINER, kinds.VEHICLE_IN_CONTAINER):
        vins = []
        for row in rows:
            number = text(row.get("number"))
            row_vins = [text(vin) for vin in row.get("vins") or [] if text(vin)] if isinstance(row.get("vins"), list) else []
            if packing_type == kinds.CONTAINER:
                size, seal = text(row.get("size")), text(row.get("seal"))
                if not (number or size or seal):
                    continue
                if size not in container_sizes():
                    errors.append(f"Choose the size of container {number or len(clean_rows) + 1}.")
                if not seal:
                    errors.append(f"Enter the seal number of container {number or len(clean_rows) + 1}.")
                clean_rows.append({"number": number, "size": size, "seal": seal})
            else:
                if not (number or row_vins):
                    continue
                if not row_vins:
                    errors.append(f"Enter at least one VIN for container {number or len(clean_rows) + 1}.")
                seen_vins += row_vins
                clean_rows.append({"number": number, "vins": row_vins})
            if not CONTAINER_NUMBER.fullmatch(number):
                errors.append(f"Container number {number or '(blank)'} must be four letters and seven digits, e.g. TRNU1234567.")
        if not clean_rows:
            errors.append("Enter at least one container.")
        numbers = [row["number"] for row in clean_rows]
        if len(set(numbers)) != len(numbers):
            errors.append("A container number is entered twice.")
    elif packing_type == kinds.VEHICLE:
        seen_vins = vins
        if not vins:
            errors.append("Enter at least one VIN.")
    for vin in seen_vins:
        if not VIN.fullmatch(vin):
            errors.append(f"VIN {vin} must be 5 to 30 letters and digits.")
    if len(set(seen_vins)) != len(seen_vins):
        errors.append("A VIN is entered twice.")
    return clean_rows, vins, errors


class CargoError(Exception):
    """The change cannot be made; the message is shown to the instructor."""


def bl_stages(bl):
    """The stages this BL goes through: a master BL skips the house stages."""
    return [stage for stage in STAGES if bl.has_master or not stage.house]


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


def bl_number(manifest, also=()):
    """The next generated BL number; ``also`` holds numbers taken but not saved yet."""
    from .models import CargoBl

    prefix = f"{manifest.carrier_code}U{timezone.localdate():%y}"
    taken = CargoBl.objects.filter(Q(number__startswith=prefix) | Q(master_number__startswith=prefix))
    return next_number(prefix, [*taken.values_list("number", flat=True), *taken.values_list("master_number", flat=True), *also], 6)


def add_bl(bl):
    """Give a new BL the next sequence on its manifest, and numbers where none were typed."""
    from .models import CargoBl

    with transaction.atomic():
        type(bl.manifest).objects.select_for_update().get(pk=bl.manifest_id)
        bl.sequence = (CargoBl.objects.filter(manifest_id=bl.manifest_id).order_by("-sequence").values_list("sequence", flat=True).first() or 0) + 1
        if bl.has_master and not bl.master_number:
            bl.master_number = bl_number(bl.manifest)
        return save_with_number(bl, "number", lambda: bl_number(bl.manifest, [bl.master_number]))


def _record(owner, stages, user, number, at, event_model, owner_field):
    """Record the next of ``stages`` for a locked owner. ``number`` is the stage the page showed."""
    last = owner.events.order_by("-stage").first()
    later = [stage for stage in stages if not last or stage.number > last.stage]
    if not later or later[0].number != number:
        raise CargoError("This stage was already recorded. The page now shows where it is.")
    at = at or timezone.now()
    if last and at < last.at:
        raise CargoError("The date and time cannot be before the stage before it.")
    if at > timezone.now():
        raise CargoError("The date and time cannot be in the future.")
    return event_model.objects.create(**{owner_field: owner}, stage=number, at=at, recorded_by=user)


def _undo(owner, number):
    last = owner.events.order_by("-stage").first()
    if not last or last.stage != number:
        raise CargoError("That is no longer the latest stage. The page now shows where it is.")
    last.delete()


def record_stage(bl_id, user, number, at=None):
    from .models import CargoBl, CargoTrackingEvent

    with transaction.atomic():
        bl = CargoBl.objects.select_for_update().get(pk=bl_id)
        return _record(bl, bl_stages(bl), user, number, at, CargoTrackingEvent, "bl")


def undo_stage(bl_id, number):
    from .models import CargoBl

    with transaction.atomic():
        _undo(CargoBl.objects.select_for_update().get(pk=bl_id), number)


def record_manifest_stage(manifest_id, user, number, at=None):
    from .models import CargoManifest, CargoManifestEvent

    with transaction.atomic():
        manifest = CargoManifest.objects.select_for_update().get(pk=manifest_id)
        return _record(manifest, MANIFEST_STAGES, user, number, at, CargoManifestEvent, "manifest")


def undo_manifest_stage(manifest_id, number):
    from .models import CargoManifest

    with transaction.atomic():
        _undo(CargoManifest.objects.select_for_update().get(pk=manifest_id), number)


def progress(stages, events):
    """(next stage or None, latest stage or None) for an owner's recorded events."""
    done = {event.stage for event in events}
    latest = max(done, default=0)
    return next((stage for stage in stages if stage.number > latest), None), (stage_by_number(stages, latest) if latest else None)


def stage_by_number(stages, number):
    return next(stage for stage in stages if stage.number == number)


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
    place = {"": ("", ""), "terminal": (bl.terminal_code, bl.terminal_name), "delivery": (bl.delivery_code, bl.delivery_name)}
    own = (f"{bl.packages} {bl.package_unit}", bl.gross_weight)
    master = (f"{bl.master_packages} {bl.package_unit}" if bl.master_packages is not None else "", bl.master_gross_weight) if bl.has_master else own
    rows = []
    for event in bl.events.all():
        stage = stage_by_number(STAGES, event.stage)
        code, name = place[stage.place]
        package, weight = master if stage.master else own
        rows.append({"status": stage.name, "at": event.at, "code": code, "name": name, "package": package, "weight": weight,
                     "carry_type": stage.carry_type, "carry_date": event.at if stage.carry_type else None})
    manifest_dates = {event.stage: event.at for event in bl.manifest.events.all()}
    arrival = next((row["at"] for row, event in zip(rows, bl.events.all()) if event.stage == ARRIVAL_STAGE), None)
    latest = rows[-1] if rows else None
    return {
        "rows": [{"number": number, **row} for number, row in enumerate(rows, start=1)][::-1],
        "current_status": latest["status"] if latest else "",
        # Stages with no place, such as the BL approvals, leave the last location as it was.
        "last_location": next((row["name"] for row in reversed(rows) if row["name"]), ""),
        "dates": [(stage.name, manifest_dates.get(stage.number)) for stage in MANIFEST_STAGES] + [("Actual Date of Arrival", arrival)],
    }
