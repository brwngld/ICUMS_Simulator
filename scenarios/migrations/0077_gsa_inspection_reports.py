"""The GSA's inspection report applications (GS01-GS22), each with one process (GS0101 "GS01 Process 01", ...).

Added for every database, so the VPS has what was set up locally. Existing rows are left as they are.
"""

from django.db import migrations

APPLICATIONS = [
    ("GS01", "GSA Insp Report High Risk Goods"),
    ("GS02", "GSA Insp Report Food Products"),
    ("GS03", "GSA Insp Report For Pharmaceuticals"),
    ("GS04", "GSA Insp Rep Electrical Applliances"),
    ("GS05", "GSA Insp Report Electrical Products"),
    ("GS06", "GSA Insp Report Electrical Cables"),
    ("GS07", "GSA Insp Report Electronic Products"),
    ("GS08", "GSA Insp Rep LPG Cylinders Or Acce"),
    ("GS09", "GSA Inspection Report Toys"),
    ("GS10", "GSA Insp Rep Chemical and Allied Products"),
    ("GS11", "GSA Insp Report Building Materials"),
    ("GS12", "GSA Inspection Report Used Goods"),
    ("GS13", "GSA Insp Report Petroleum Products"),
    ("GS14", "GSA Insp Report Pyrotechnic Products"),
    ("GS15", "GSA Insp Report Motor Vehicles Batteries"),
    ("GS16", "GSA Insp Rep Alcohol or Non Alcohols"),
    ("GS17", "GSA Insp Report African Textiles"),
    ("GS18", "GSA Insp Report Arms and Ammutions"),
    ("GS19", "GSA Insp Rep Agricultural Implement"),
    ("GS20", "GSA Insp Report Vehicle Spares"),
    ("GS21", "GSA Insp Rep Industrial Machinery"),
    ("GS22", "GSA Insp Report Vehicles"),
]


def add_applications(apps, schema_editor):
    MdaAgency = apps.get_model("scenarios", "MdaAgency")
    MdaApplication = apps.get_model("scenarios", "MdaApplication")
    MdaProcess = apps.get_model("scenarios", "MdaProcess")
    gsa = MdaAgency.objects.filter(code__iexact="GSA").first() or MdaAgency.objects.create(
        code="GSA", name="Ghana Standards Authority", document_codes="027")
    for code, name in APPLICATIONS:
        application = MdaApplication.objects.filter(mda=gsa, code__iexact=code).first() or MdaApplication.objects.create(
            mda=gsa, code=code, name=name)
        if not MdaProcess.objects.filter(application=application, code__iexact=f"{code}01").exists():
            MdaProcess.objects.create(application=application, code=f"{code}01", name=f"{code} Process 01")


class Migration(migrations.Migration):
    dependencies = [("scenarios", "0076_opt_in_out")]

    operations = [migrations.RunPython(add_applications, migrations.RunPython.noop)]
