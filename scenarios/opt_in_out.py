"""Opt In/Out requests (Single Window > Registration > Opt In/Out Request).

A student submits a request for GSA product groups; it is given an Opt No. and
a Product Group Fee bill, paid like a BOE's bills (scenarios.bill_payments).
The bill is the highest fee of its product groups, once: two groups of the
same fee cost that fee, not twice. Paying approves the request, and its
product groups are opted in until 31 December of that year.

GFZA's branches are not known yet, so only GSA requests can be submitted.
"""

from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

MDAS = {"GSA": "GSA, Ghana Standards Authority", "GFZA": "GFZA, Ghana Free Zone Authority"}
BRANCHES = {
    "GSA": [("AFO1", "AFLAO"), ("CUHQ", "CUSTOMS HEADQUARTERS"), ("ELU1", "ELUBO"), ("KIA1", "KIA"), ("KMS1", "KUMASI"),
            ("TKD1", "TAKORADI"), ("TMA1", "TEMA")],
    "GFZA": [],
}
#: The form's Type Code choices, stored as the record shows them.
TYPE_CODES = {"IM": "IMP", "IMP": "IMP"}
#: GSA product groups and their fees (GHS). The codes are the simulator's own.
GSA_PRODUCTS = [
    ("Shopping Malls/Impex/Super Markets", Decimal("22800")),
    ("Office equipment and Stationery (Large Scale)", Decimal("4560")),
    ("Office equipment and Stationery (Small Scale)", Decimal("2280")),
    ("Printing press equipment and accessories", Decimal("2280")),
    ("Gaming Items", Decimal("1150")),
    ("Solar Panels and Accessories", Decimal("2280")),
    ("Cement Products", Decimal("5700")),
    ("Iron Rods, Steel sheets, Steel coils", Decimal("2280")),
    ("Roofing materials", Decimal("2280")),
    ("Floor tiles", Decimal("2280")),
    ("Other Building Materials - Prefabricated structures, door locks, louvers, painting items accessories", Decimal("2280")),
    ("Sanitary wares - WCs, Sinks, taps and accessories etc", Decimal("2280")),
    ("Telecommunication Equipment and accessories", Decimal("2280")),
    ("Mobile phones and accessories", Decimal("2280")),
    ("Furniture", Decimal("2280")),
    ("Industrial Machinery and accessories", Decimal("5700")),
    ("Mining equipment/Items", Decimal("5700")),
    ("Construction Equipment/items", Decimal("5700")),
    ("Petroleum Exploration Equipment/Items", Decimal("5700")),
    ("Weighing and other Measuring Instruments", Decimal("1140")),
    ("Pharmaceutical Products", Decimal("3420")),
    ("Cosmetics / toiletry Products", Decimal("2280")),
    ("Medical Devices", Decimal("2280")),
    ("Tobacco Products", Decimal("5700")),
    ("Food Products", Decimal("2280")),
    ("Frozen Products", Decimal("2280")),
    ("Chemicals & Allied Products", Decimal("2280")),
    ("Plastic Granules", Decimal("2280")),
    ("Plastic Products", Decimal("2280")),
    ("Large Scale Automobile Dealers - New Vehicles (Vehicles, Spare Parts and Lubricants)", Decimal("5700")),
    ("Garages - Used Vehicles (Vehicles and Spare Parts)", Decimal("2280")),
    ("Individual Vehicle imports", Decimal("570")),
    ("Vehicle Spare Parts only", Decimal("1710")),
    ("Motor cycles, Bicycles and accessories", Decimal("1140")),
    ("Petroleum Products - Petrol, Diesel, Kerosene and LPG", Decimal("5700")),
    ("Engine Oil/Lubricants/ Gas Refrigerant", Decimal("2280")),
    ("LPG Cylinders & Accessories", Decimal("2280")),
    ("Fuel Additives", Decimal("1140")),
    ("Water Purifying equipment /Items", Decimal("2280")),
    ("Power Generators and accessories", Decimal("2280")),
    ("Electrical and Electronic Products", Decimal("2280")),
    ("Electricals cables and accessories", Decimal("2280")),
    ("Textiles and its raw materials", Decimal("2280")),
    ("Arms and Ammunition", Decimal("5700")),
    ("Pyrotechnic Products", Decimal("2280")),
    ("Raw Materials for Agriculture - Fertilizer and Agrochemicals", Decimal("1140")),
    ("Used products - Household items, clothing, bags and shoes", Decimal("570")),
    ("Farming implements - cutlasses, hoes, etc", Decimal("570")),
    ("Cooking and serving utensils", Decimal("570")),
    ("Other undefined products", Decimal("570")),
    ("Re-labelling (Packaging) - Non-Compliance", Decimal("2736")),
    ("Absence of Certificate of Conformity, CoC/Certificate of Analysis, CoA - Penalty", Decimal("5130")),
]
PRODUCTS = {f"{index:03d}": (name, fee) for index, (name, fee) in enumerate(GSA_PRODUCTS, start=1)}
PRODUCT_CODES = {name: code for code, (name, _) in PRODUCTS.items()}
BILL_DUE_AFTER = timedelta(days=99)
PERSONAL_EFFECTS_NOTE = "\u203b FOR PERSONAL EFFECTS SEE THE DIRECTOR GENERAL OR HIS REPRESENTATIVE"


class OptInOutError(Exception):
    """The request cannot be submitted; the message is shown to the student."""


def bill_amount(fees):
    """The highest fee, once."""
    return max(fees, default=Decimal("0"))


def _next(prefix, taken):
    numbers = [int(number[len(prefix):]) for number in taken if number[len(prefix):].isdigit()]
    return f"{prefix}{max(numbers, default=0) + 1:06d}"


def _clean(data):
    """The request's fields and product codes, or OptInOutError."""
    from .models import TrainingStakeholder

    text = lambda name, limit: str(data.get(name) or "").strip()[:limit]
    mda = text("mda", 8).upper()
    if mda not in MDAS:
        raise OptInOutError("Select the MDA.")
    if mda != "GSA":
        raise OptInOutError("Only GSA requests can be submitted for now.")
    branches = dict(BRANCHES[mda])
    branch = text("branch", 12).upper()
    if branch not in branches:
        raise OptInOutError("Select the MDA Branch.")
    code = text("importer_code", 40).upper()
    importer = TrainingStakeholder.objects.select_related("merged_into").filter(code=code).first() if code else None
    if importer and importer.merged_into_id:
        importer = importer.merged_into
    if not importer or not importer.is_active:
        raise OptInOutError("Search the Importer Code and choose the importer.")
    type_code = text("type_code", 8).upper()
    if type_code not in TYPE_CODES:
        raise OptInOutError("Select the Type Code.")
    address = text("importer_address", 1000)
    if not address:
        raise OptInOutError("Enter the Importer Address.")
    names = [str(item).strip() for item in data.get("products") or [] if str(item).strip()]
    if not names:
        raise OptInOutError("Choose at least one Product Group.")
    if any(name not in PRODUCT_CODES for name in names):
        raise OptInOutError("Choose the Product Groups from the list.")
    codes = [PRODUCT_CODES[name] for name in names]
    if len(set(codes)) != len(codes):
        raise OptInOutError("A Product Group is chosen twice.")
    names = [importer.name, *importer.additional_names.values_list("name", flat=True)]
    chosen = text("importer_name", 200)
    return {
        "mda": mda, "branch_code": branch, "branch_name": branches[branch], "importer_code": importer.code,
        "importer_name": chosen if chosen in names else names[0], "type_code": TYPE_CODES[type_code],
        "importer_tel": text("importer_tel", 40), "importer_fax": text("importer_fax", 40), "importer_address": address,
    }, codes


def submit(owner, data, session=None):
    """Submit an Opt In/Out request and issue its Product Group Fee bill (``session``: a recording's)."""
    from .models import BoeBill, OptInOutItem, OptInOutRequest

    fields, codes = _clean(data)
    now = timezone.now()
    year = f"{timezone.localtime(now):%y}"
    for _ in range(5):
        try:
            with transaction.atomic():
                prefix = f"OPT{fields['mda']}{year}"
                # Numbers are counted across demonstration requests too, which the ordinary manager hides.
                request = OptInOutRequest.all_objects.create(
                    owner=owner, submitted_at=now, demonstration_session=session,
                    opt_no=_next(prefix, OptInOutRequest.all_objects.filter(opt_no__startswith=prefix).values_list("opt_no", flat=True)),
                    **fields)
                items = OptInOutItem.objects.bulk_create(
                    OptInOutItem(request=request, position=position, code=code, name=PRODUCTS[code][0], fee=PRODUCTS[code][1])
                    for position, code in enumerate(codes, start=1))
                bill_prefix = f"OPTB{year}"
                BoeBill.objects.create(
                    opt_request=request, kind=BoeBill.Kind.OPT_IN_OUT, version=1,
                    number=_next(bill_prefix, BoeBill.objects.filter(number__startswith=bill_prefix).values_list("number", flat=True)),
                    amount=bill_amount(item.fee for item in items), issued_at=now, due_date=timezone.localdate(now) + BILL_DUE_AFTER)
            return request
        except IntegrityError:
            continue
    raise OptInOutError("The request could not be numbered. Please try again.")


#: Shown when a GSA application is made for an importer without a current GSA Opt In/Out registration.
GSA_WARNING = "This TIN can not be issued with the GSA's Inspection Report."


def gsa_registered(owner, tin, demonstration=False):
    """Has this importer TIN a paid GSA Opt In/Out request of this year, among the student's own?
    (``demonstration``: a recording's check, where the instructor's paid demonstration requests count too.)"""
    from .models import OptInOutRequest

    tin = str(tin or "").strip().upper()
    if not tin:
        return False
    today = timezone.localdate()
    rows = OptInOutRequest.all_objects if demonstration else OptInOutRequest.objects
    return rows.filter(
        owner=owner, mda="GSA", importer_code__iexact=tin, status=OptInOutRequest.Status.APPROVAL,
        approved_at__date__gte=today.replace(month=1, day=1),
    ).exists()


def set_paid(bills, paid_at):
    """Approve the Opt In/Out requests of bills just paid, or (paid_at None) send them back to Submit."""
    from .models import OptInOutRequest

    status = OptInOutRequest.Status.APPROVAL if paid_at else OptInOutRequest.Status.SUBMIT
    OptInOutRequest.objects.filter(bills__in=bills).update(status=status, approved_at=paid_at)
