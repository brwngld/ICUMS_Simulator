"""MDAs gain the eDocument type codes they issue (2026-12-11), seeded where
the UCR document list names the MDA's permit or certificate."""

from django.db import migrations, models

DOCUMENT_CODES = {
    "APD": "076", "ECOM": "048,097", "EPA": "042", "FDA": "049", "GCOO": "055",
    "GFZA": "040", "GIPC": "008", "GMMB": "023,096", "GNPC": "091", "GSA": "027",
    "MFA": "007", "MFIS": "088", "MINC": "046", "MOF": "063", "MOFA": "079",
    "MOH": "015", "MOIN": "053,054,072", "MOTE": "074", "MOTI": "017", "NPA": "094",
    "PPRS": "032", "TIDD": "077", "VSD": "011",
}


def seed(apps, schema_editor):
    MdaAgency = apps.get_model("scenarios", "MdaAgency")
    for code, documents in DOCUMENT_CODES.items():
        MdaAgency.objects.filter(code=code, document_codes="").update(document_codes=documents)


class Migration(migrations.Migration):
    dependencies = [("scenarios", "0062_customs_area_codes")]

    operations = [
        migrations.AddField(
            model_name="mdaagency",
            name="document_codes",
            field=models.CharField(blank=True, max_length=120, help_text="eDocument type codes this MDA issues, comma-separated (e.g. 027). On the BOE Documents tab their references are picked from the UCR, not typed."),
        ),
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
