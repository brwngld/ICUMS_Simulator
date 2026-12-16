"""Every GSA process is "Process 01": GS01 Process -> GS01 Process 01, ... (2026-12-16)."""

from django.db import migrations


def rename(apps, schema_editor):
    MdaProcess = apps.get_model("scenarios", "MdaProcess")
    for process in MdaProcess.objects.filter(application__mda__code__iexact="GSA").select_related("application"):
        old = f"{process.application.code} Process"
        if process.name == old:
            process.name = f"{old} 01"
            process.save(update_fields=("name",))


class Migration(migrations.Migration):
    dependencies = [("scenarios", "0077_gsa_inspection_reports")]

    operations = [migrations.RunPython(rename, migrations.RunPython.noop)]
