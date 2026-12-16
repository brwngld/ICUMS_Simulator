"""Opt In/Out requests can belong to a demonstration recording, and carry created/updated times (2026-12-16)."""
import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


def stamp_existing(apps, schema_editor):
    """Existing requests were created and last changed when they were submitted (or approved)."""
    OptInOutRequest = apps.get_model("scenarios", "OptInOutRequest")
    for request in OptInOutRequest.objects.all().only("pk", "submitted_at", "approved_at"):
        OptInOutRequest.objects.filter(pk=request.pk).update(
            created_at=request.submitted_at, updated_at=request.approved_at or request.submitted_at)


class Migration(migrations.Migration):

    dependencies = [
        ("hybrid", "0026_demonstration_event_occurred_at"),
        ("scenarios", "0080_mda_request_location"),
    ]

    operations = [
        migrations.AddField(
            model_name="optinoutrequest",
            name="demonstration_session",
            field=models.ForeignKey(
                blank=True, editable=False, null=True, on_delete=django.db.models.deletion.CASCADE,
                related_name="opt_in_out_requests", to="hybrid.demonstrationsession",
                help_text="Server-set scope for a demonstration record. Null means an ordinary record; the ordinary manager never returns these rows.",
            ),
        ),
        migrations.AddField(
            model_name="optinoutrequest",
            name="created_at",
            field=models.DateTimeField(auto_now_add=True, default=django.utils.timezone.now),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="optinoutrequest",
            name="updated_at",
            field=models.DateTimeField(auto_now=True),
        ),
        migrations.AlterModelOptions(
            name="optinoutrequest",
            options={"base_manager_name": "all_objects", "ordering": ("-submitted_at", "-pk")},
        ),
        migrations.AlterModelManagers(
            name="optinoutrequest",
            managers=[("objects", models.Manager()), ("all_objects", models.Manager())],
        ),
        migrations.RunPython(stamp_existing, migrations.RunPython.noop),
    ]
