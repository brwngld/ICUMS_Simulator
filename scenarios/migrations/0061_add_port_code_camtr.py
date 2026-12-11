"""Add CAMTR, Montreal (Canada): a port Bernard asked for on 2026-12-11,
ahead of the Common Code batches that will cover it."""

from django.db import migrations


def add(apps, schema_editor):
    PortCode = apps.get_model("scenarios", "PortCode")
    PortCode.objects.get_or_create(
        code="CAMTR",
        defaults={"name": "Montreal", "country_code": "CA", "country_name": "Canada", "is_active": True},
    )


def remove(apps, schema_editor):
    apps.get_model("scenarios", "PortCode").objects.filter(code="CAMTR", name="Montreal").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("scenarios", "0060_seed_port_codes_batch2"),
    ]

    operations = [
        migrations.RunPython(add, remove),
    ]
