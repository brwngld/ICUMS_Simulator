"""Add GHTEM, Tema (Bernard, 2026-12-18).

The seeded ICUMS port list does not carry it; it was only added by hand on
some databases. An existing row is left as it is."""

from django.db import migrations


def add_tema(apps, schema_editor):
    PortCode = apps.get_model("scenarios", "PortCode")
    PortCode.objects.get_or_create(code="GHTEM", defaults={"name": "Tema", "country_code": "GH", "country_name": "Ghana", "is_active": True})


class Migration(migrations.Migration):

    dependencies = [("scenarios", "0081_opt_in_out_demonstration")]

    operations = [migrations.RunPython(add_tema, migrations.RunPython.noop)]
