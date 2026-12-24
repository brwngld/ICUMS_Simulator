"""The five errors the Common errors list starts with (wording approved 2026-12-22)."""
from django.db import migrations

ERRORS = [
    ("No Invoice or Proforma Invoice", "to the UCR before requesting approval",
     "The UCR has no Invoice (003) or Proforma Invoice (104) attached.",
     "Search the UCR, click Amend and attach the invoice. Then save the application again."),
    ("No GSA registration", "can not be issued with the GSA's Inspection Report",
     "The importer has no current GSA registration.",
     "Create an Opt In/Out request for GSA and complete it. Then return to this application."),
    ("DPM, but the BL isn't manifested", "has not been manifested, so this declaration can't use DPM",
     "DPM is only for a BL that has been manifested.",
     "Delete this draft in Search BOE and create the BOE again with CL. Plan PMD."),
    ("Manifest No. missing or wrong", "The manifest for BL/AWB\nis not the manifest of BL/AWB",
     "The BL has been manifested, so the BOE must carry its Manifest No.",
     "Enter the first part of the Cargo Reference No. on the BL/AWB tab, then save."),
    ("Correction Query", "Correction Query",
     "A customs officer found something to correct in the BOE.",
     "Read the remark on the Customs Response tab. Then create a Simple Amendment, correct it and submit."),
]


def add_errors(apps, schema_editor):
    CommonError = apps.get_model("hybrid", "CommonError")
    for title, phrases, why, what_to_do in ERRORS:
        CommonError.objects.get_or_create(title=title, defaults={"phrases": phrases, "why": why, "what_to_do": what_to_do})


class Migration(migrations.Migration):
    dependencies = [("hybrid", "0027_commonerror")]
    operations = [migrations.RunPython(add_errors, migrations.RunPython.noop)]
