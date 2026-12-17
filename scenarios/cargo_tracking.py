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
from decimal import Decimal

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
    # Only BLs whose final destination (place of delivery) is this terminal go
    # through it; or every BL except those (2026-12-17).
    destination: str = ""
    not_destination: str = ""
    # Recorded by the system, never with the instructor's stage button.
    automatic: bool = False


def _numbered(*stages):
    return tuple(Stage(number, *stage) for number, stage in enumerate(stages, start=1))


MPS3 = "WTTMA1MPS3"
IMPORT_CLEARANCE = "[50] Import Clearance(IM4/IM5/IM6)"
MANIFEST_STAGES = _numbered(
    ("Manifest Submission Date",), ("Manifest Approval Date",), ("Discharge Declaration Submission Date",),
    ("Discharge Declaration Confirmation Date",), ("Discharge Declaration Approval Date",),
)
# Numbers are stored with each recorded stage, so new stages are only ever
# added at the end; their order on a BL comes from the numbers.
STAGES = _numbered(
    ("BL Submitted(Master)", "", "", False, True),
    ("BL Approved(Master)", "", "", False, True),
    ("BL Submitted(House)", "", "", True),
    ("BL Approved(House)", "", "", True),
    ("Tally Submitted", "terminal"),
    ("Tally Approved", "terminal"),
    # Leaving the terminal for the final destination; the arrival there is
    # reported automatically (2026-12-17).
    ("Gate Out Confirm", "terminal", "[56] ICD Transfer", False, False, "", MPS3),
    ("Auto Carry In Report Approved", "delivery", "[11] ICD Transfer Declaration", False, False, "", MPS3, True),
    ("Gate In Confirm", "delivery", "[11] ICD Transfer Declaration", False, False, "", MPS3),
    # Final destination MPS3: Tally Approved, then Carry In Terminal (2026-12-17).
    ("Carry In Terminal", "terminal", "", False, False, MPS3),
    # Recorded when a BOE carrying the BL's manifest gets its BOE number.
    ("BOE Declaration Release", "delivery", "", False, False, "", MPS3, True),
    ("Gate Out Confirm", "delivery", IMPORT_CLEARANCE, False, False, "", MPS3),
    ("Gate Out Confirm End", "delivery", IMPORT_CLEARANCE, False, False, "", MPS3),
)
GATE_OUT_STAGE = 7
AUTO_CARRY_IN_STAGE = 8
GATE_IN_STAGE = 9
CARRY_IN_STAGE = 10
BOE_RELEASE_STAGE = 11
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
                seal = text(row.get("seal"))
                if not (number or seal or row_vins):
                    continue
                if not seal:
                    errors.append(f"Enter the seal number of container {number or len(clean_rows) + 1}.")
                if not row_vins:
                    errors.append(f"Enter at least one VIN for container {number or len(clean_rows) + 1}.")
                seen_vins += row_vins
                clean_rows.append({"number": number, "seal": seal, "vins": row_vins})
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
    """The change cannot be made; the message is shown to the instructor (on ``field``, or the form)."""

    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field


def destination(bl):
    return (bl.delivery_code or "").strip().upper()


def bl_stages(bl):
    """The stages this BL goes through: a master BL its master stages, a house BL its house stages
    (it shows its master's), and the terminal and delivery stages of its final destination."""
    final = destination(bl)
    return [stage for stage in STAGES
            if not (stage.house if not bl.has_master else stage.master)
            and (not stage.destination or stage.destination == final)
            and (not stage.not_destination or stage.not_destination != final)]


def manifested_stage(bl):
    """The stage after which a BOE must give this BL's manifest number."""
    return CARRY_IN_STAGE if destination(bl) == MPS3 else GATE_IN_STAGE


def is_manifested(bl):
    return bl.events.filter(stage=manifested_stage(bl)).exists()


def _auto(bl, number, at):
    """Record an automatic stage once, if this BL goes through it."""
    from .models import CargoTrackingEvent

    if any(stage.number == number for stage in bl_stages(bl)) and not bl.events.filter(stage=number).exists():
        CargoTrackingEvent.objects.create(bl=bl, stage=number, at=at)


def carry_in_after_gate_out(bl, at=None):
    """Auto Carry In Report Approved: once the BL has left its terminal (Gate Out Confirm) for a
    final destination elsewhere, its arrival there is reported automatically."""
    if bl.events.filter(stage=GATE_OUT_STAGE).exists():
        _auto(bl, AUTO_CARRY_IN_STAGE, at or timezone.now())


def record_boe_release(bl, at=None):
    """BOE Declaration Release, when a BOE carrying this BL's manifest gets its BOE number."""
    if is_manifested(bl):
        _auto(bl, BOE_RELEASE_STAGE, at or timezone.now())


def _figures(rows):
    return sum(row.packages for row in rows), sum((row.gross_weight for row in rows), Decimal(0))


def _kg(value):
    return f"{value:,.2f} KG"


def house_problems(bl):
    """What stops a house BL fitting its master: packages and weight beyond what is left, containers
    or VINs not on the master, or VINs already on another house BL. Copies the master's sizes and seals."""
    master = bl.master
    others = list(master.houses.exclude(pk=bl.pk)) if bl.pk else list(master.houses.all())
    packages, weight = _figures(others)
    errors = []
    if packages + (bl.packages or 0) > master.packages:
        errors.append(f"Master BL {master.number} has {master.packages} {master.package_unit}; its other house BLs have "
                      f"{packages}, so this one can have at most {master.packages - packages}.")
    if bl.gross_weight is not None and weight + bl.gross_weight > master.gross_weight:
        errors.append(f"Master BL {master.number} weighs {_kg(master.gross_weight)}; its other house BLs weigh "
                      f"{_kg(weight)}, so this one can weigh at most {_kg(master.gross_weight - weight)}.")
    on_master = {row["number"]: row for row in master.container_list}
    for row in bl.containers:
        source = on_master.get(row["number"])
        if not source:
            errors.append(f"Container {row['number']} is not on master BL {master.number}.")
            continue
        row["seal"] = source.get("seal", "")
        if "size" in row:
            row["size"] = source.get("size", "")
        for vin in row.get("vins", []):
            if vin not in source.get("vins", []):
                errors.append(f"VIN {vin} is not in container {row['number']} on master BL {master.number}.")
    if bl.packing_type == master.PackingType.VEHICLE:
        errors += [f"VIN {vin} is not on master BL {master.number}." for vin in bl.vins if vin not in master.vins]
    taken = {row["vin"]: other.number for other in others for row in other.vehicle_list}
    errors += [f"VIN {row['vin']} is already on house BL {taken[row['vin']]}." for row in bl.vehicle_list if row["vin"] in taken]
    return errors


def master_problems(bl):
    """What a change to a master BL would break for the house BLs under it."""
    houses = list(bl.houses.all()) if bl.pk else []
    if not houses:
        return []
    errors = []
    if bl.bl_type != bl.BlType.MASTER:
        errors.append("This BL has house BLs, so it stays a Master BL.")
    if any(house.packing_type != bl.packing_type for house in houses):
        # Its containers and VINs would not match either; this says why.
        return errors + ["Its house BLs use its packing type, so it cannot change."]
    packages, weight = _figures(houses)
    if bl.packages < packages:
        errors.append(f"Its house BLs have {packages} {bl.package_unit} together, so it needs at least that many.")
    if bl.gross_weight is not None and bl.gross_weight < weight:
        errors.append(f"Its house BLs weigh {_kg(weight)} together, so it must weigh at least that.")
    on_master = {row["number"]: row for row in bl.container_list}
    vins = {row["vin"] for row in bl.vehicle_list}
    for house in houses:
        errors += [f"Container {row['number']} is on house BL {house.number}." for row in house.container_list if row["number"] not in on_master]
        errors += [f"VIN {row['vin']} is on house BL {house.number}." for row in house.vehicle_list if row["vin"] not in vins]
    return errors


def _check(bl):
    """Check a BL against its master, or its house BLs, with the master locked."""
    from .models import CargoBl

    if bl.has_master:
        bl.master = CargoBl.objects.select_for_update().get(pk=bl.master_id)
        problems = house_problems(bl)
    else:
        bl.master = None
        problems = master_problems(bl)
    if problems:
        raise CargoError(problems[0])


def _copy_to_houses(bl):
    """House BLs show their master's container sizes and seals."""
    if bl.has_master or not bl.pk:
        return
    for house in bl.houses.all():
        before = [dict(row) for row in house.containers]
        house_problems(house)
        if house.containers != before:
            house.save(update_fields=["containers"])


def update_bl(bl):
    """Save an edited BL after checking it against its master or house BLs."""
    from .models import CargoBl

    with transaction.atomic():
        before = CargoBl.objects.select_for_update().get(pk=bl.pk)
        _check(bl)
        bl.save()
        _copy_to_houses(bl)
        # A new final destination keeps the stages so far (2026-12-17); if the
        # BL has already left its terminal, its carry in there is reported.
        if destination(before) != destination(bl):
            carry_in_after_gate_out(bl)
    return bl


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
                raise CargoError("This number is already used.", "number")
    raise CargoError("No free number was found. Try again.", "number")


def manifest_number(manifest):
    from .models import CargoManifest

    prefix = f"{timezone.localdate():%y}{manifest.carrier_code}"
    return next_number(prefix, CargoManifest.objects.filter(number__startswith=prefix).values_list("number", flat=True), 6)


def bl_number(manifest, also=()):
    """The next generated BL number; ``also`` holds numbers taken but not saved yet."""
    from .models import CargoBl

    prefix = f"{manifest.carrier_code}U{timezone.localdate():%y}"
    return next_number(prefix, [*CargoBl.objects.filter(number__startswith=prefix).values_list("number", flat=True), *also], 6)


def add_bl(bl):
    """Give a new BL the next sequence on its manifest, and numbers where none were typed."""
    from .models import CargoBl

    with transaction.atomic():
        type(bl.manifest).objects.select_for_update().get(pk=bl.manifest_id)
        bl.sequence = (CargoBl.objects.filter(manifest_id=bl.manifest_id).order_by("-sequence").values_list("sequence", flat=True).first() or 0) + 1
        _check(bl)
        return save_with_number(bl, "number", lambda: bl_number(bl.manifest))


def _record(owner, stages, user, number, at, event_model, owner_field):
    """Record the next of ``stages`` for a locked owner. ``number`` is the stage the page showed.
    Automatic stages are skipped: the system records them."""
    last = owner.events.order_by("-stage").first()
    later = [stage for stage in stages if (not last or stage.number > last.stage) and not stage.automatic]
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
        first_house = next(stage.number for stage in STAGES if stage.house)
        if bl.has_master and number == first_house:
            # A house BL is submitted after its master BL.
            if not bl.master_id:
                raise CargoError("Choose this BL's master BL first.")
            submitted = bl.master.events.filter(stage=STAGES[0].number).first()
            if not submitted:
                raise CargoError(f"Record {STAGES[0].name} on master BL {bl.master.number} first.")
            if (at or timezone.now()) < submitted.at:
                raise CargoError("A house BL cannot be submitted before its master BL.")
        event = _record(bl, bl_stages(bl), user, number, at, CargoTrackingEvent, "bl")
        if number == GATE_OUT_STAGE:
            carry_in_after_gate_out(bl, event.at)
        return event


def undo_stage(bl_id, number):
    from .models import CargoBl, CargoTrackingEvent

    with transaction.atomic():
        bl = CargoBl.objects.select_for_update().get(pk=bl_id)
        if number == STAGES[0].number and CargoTrackingEvent.objects.filter(bl__master=bl).exists():
            raise CargoError("Its house BLs are already submitted, so this stage stays.")
        # Undoing Gate Out Confirm takes back the carry in it reported.
        if number == GATE_OUT_STAGE:
            bl.events.filter(stage=AUTO_CARRY_IN_STAGE).delete()
        _undo(bl, number)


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
    """(next stage to record or None, latest stage the instructor recorded or None) for an owner's events."""
    done = {event.stage for event in events}
    latest = max(done, default=0)
    by_hand = [stage.number for stage in stages if stage.number in done and not stage.automatic]
    last = max(by_hand, default=0)
    return (next((stage for stage in stages if stage.number > latest and not stage.automatic), None),
            stage_by_number(stages, last) if last else None)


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
    # A house BL shows its master's stages, with the master's packages and weight.
    events = [(event, own) for event in bl.events.all()]
    if bl.has_master and bl.master_id:
        master = (f"{bl.master.packages} {bl.master.package_unit}", bl.master.gross_weight)
        events += [(event, master) for event in bl.master.events.all() if stage_by_number(STAGES, event.stage).master]
    rows = []
    for event, (package, weight) in sorted(events, key=lambda pair: pair[0].stage):
        stage = stage_by_number(STAGES, event.stage)
        code, name = place[stage.place]
        rows.append({"stage": stage.number, "status": stage.name, "at": event.at, "code": code, "name": name, "package": package,
                     "weight": weight, "carry_type": stage.carry_type, "carry_date": event.at if stage.carry_type else None})
    manifest_dates = {event.stage: event.at for event in bl.manifest.events.all()}
    arrival = next((row["at"] for row in rows if row["stage"] == ARRIVAL_STAGE), None)
    latest = rows[-1] if rows else None
    return {
        "rows": [{"number": number, **row} for number, row in enumerate(rows, start=1)][::-1],
        "current_status": latest["status"] if latest else "",
        # Stages with no place, such as the BL approvals, leave the last location as it was.
        "last_location": next((row["name"] for row in reversed(rows) if row["name"]), ""),
        "dates": [(stage.name, manifest_dates.get(stage.number)) for stage in MANIFEST_STAGES] + [("Actual Date of Arrival", arrival)],
    }
