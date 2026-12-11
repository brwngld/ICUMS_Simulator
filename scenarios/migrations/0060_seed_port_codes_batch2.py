"""Seed port codes extracted from the ICUMS port-code reference PDFs (batch 2,
rows 4,001-10,000 of the Common Code list: 6,000 ports, read from Bernard's
2026-12-11 export of 500-row pages 1-20). Rows 1-4,000 matched batch 1
exactly. Admin-maintained rows are left untouched."""

import json
from pathlib import Path

from django.db import migrations

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "port_codes_batch2.json"


def seed(apps, schema_editor):
    PortCode = apps.get_model("scenarios", "PortCode")
    rows = json.loads(FIXTURE.read_text(encoding="utf-8"))
    records = [
        PortCode(
            code=row["fields"]["code"],
            name=row["fields"]["name"],
            country_code=row["fields"]["country_code"],
            country_name=row["fields"]["country_name"],
            is_active=True,
        )
        for row in rows
    ]
    # ignore_conflicts keeps admin-maintained rows (e.g. GHTEM) untouched.
    PortCode.objects.bulk_create(records, ignore_conflicts=True, batch_size=500)


def unseed(apps, schema_editor):
    PortCode = apps.get_model("scenarios", "PortCode")
    codes = [row["fields"]["code"] for row in json.loads(FIXTURE.read_text(encoding="utf-8"))]
    PortCode.objects.filter(code__in=codes).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("scenarios", "0059_boedeclaration_demonstration_session_and_more"),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
