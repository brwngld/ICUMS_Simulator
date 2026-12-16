"""The FDA's permit applications (FD01-FD16), each with one process (FD0101 "FD01 Process 01", ...).

As for the GSA (0077): added for every database; existing rows are left as they are.
"""

from django.db import migrations

APPLICATIONS = [
    ("FD01", "FDA Permit Food"),
    ("FD02", "FDA Permit Drugs"),
    ("FD03", "Samples Permit"),
    ("FD04", "FDA Permit Nacortic And Psycho Subs"),
    ("FD05", "FDA Permit Cosmetics"),
    ("FD06", "FDA Permit Household Chemical Subs"),
    ("FD07", "FDA Permit Tobacco"),
    ("FD08", "FDA Permit Medical Devices"),
    ("FD09", "FDA Permit Food Supplements"),
    ("FD10", "FDA Permit for Raw Materials"),
    ("FD11", "FDA Permit For Raw Materials For Drugs"),
    ("FD12", "FDA Permit For Fruits and Vegetables"),
    ("FD13", "Permit For Frozen Meat and Fish"),
    ("FD14", "FDA Permit For Donation"),
    ("FD15", "FDA NON-REGULATED PRODUCTS"),
    ("FD16", "Personal Effects"),
]


def add_applications(apps, schema_editor):
    MdaAgency = apps.get_model("scenarios", "MdaAgency")
    MdaApplication = apps.get_model("scenarios", "MdaApplication")
    MdaProcess = apps.get_model("scenarios", "MdaProcess")
    fda = MdaAgency.objects.filter(code__iexact="FDA").first() or MdaAgency.objects.create(
        code="FDA", name="Food and Drugs Authority", document_codes="049")
    for code, name in APPLICATIONS:
        application = MdaApplication.objects.filter(mda=fda, code__iexact=code).first() or MdaApplication.objects.create(
            mda=fda, code=code, name=name)
        if not MdaProcess.objects.filter(application=application, code__iexact=f"{code}01").exists():
            MdaProcess.objects.create(application=application, code=f"{code}01", name=f"{code} Process 01")


class Migration(migrations.Migration):
    dependencies = [("scenarios", "0078_gsa_process_01")]

    operations = [migrations.RunPython(add_applications, migrations.RunPython.noop)]
