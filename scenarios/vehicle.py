"""Vehicle Information for vehicle items (2026-12-19).

An item whose HS code is a vehicle (for now 8702-8705 and 8711) gets a Vehicle
Information section on the Application/MDA and BOE item forms, laid out as in
Bernard's ICUMS image. The coded fields (Make, Model, Type, Colour,
Transmission, Fuel) hold a code and a name; their search lists are not built
yet, so both are typed.
"""

VEHICLE_HS_HEADINGS = ("8702", "8703", "8704", "8705", "8711")

#: (key, label, coded): the order of the ICUMS screen, two to a row.
VEHICLE_FIELDS = (
    ("chassis_number", "Chassis Number", False),
    ("cubic_capacity", "Cubic Capacity", False),
    ("vehicle_make", "Vehicle Make", True),
    ("vehicle_model", "Vehicle Model", True),
    ("vehicle_type", "Vehicle Type", True),
    ("colour", "Colour", True),
    ("transmission_type", "Transmission Type", True),
    ("engine_number", "Engine Number", False),
    ("fuel_type", "Fuel Type", True),
    ("no_of_cylinders", "No of Cylinders", False),
    ("mileage", "Mileage", False),
    ("horse_power", "Horse Power", False),
    ("number_of_doors", "Number of Doors", False),
    ("seating_capacity", "Seating Capacity", False),
    ("model_year", "Model Year", False),
    ("special_features", "Special Features", False),
)

#: Every stored key: a coded field keeps its code under the key and its name under key + "_name".
VEHICLE_KEYS = tuple(key for field, _, coded in VEHICLE_FIELDS for key in ((field, f"{field}_name") if coded else (field,)))


def is_vehicle_hs(code) -> bool:
    return "".join(ch for ch in str(code or "") if ch.isdigit())[:4] in VEHICLE_HS_HEADINGS


def clean_vehicle(entry) -> dict:
    """The vehicle keys of an item as sent by a form, trimmed."""
    entry = entry if isinstance(entry, dict) else {}
    return {key: str(entry.get(key) or "").strip()[:500 if key == "special_features" else 120] for key in VEHICLE_KEYS}


def layout():
    """VEHICLE_FIELDS as rows for the template."""
    return [{"key": key, "label": label, "coded": coded} for key, label, coded in VEHICLE_FIELDS]
