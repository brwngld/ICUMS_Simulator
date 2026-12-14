from django.db import migrations


def add_accept_events(apps, schema_editor):
    """BOEs accepted before acceptance was recorded: their first bill was issued at that moment."""
    BoeDeclaration = apps.get_model("scenarios", "BoeDeclaration")
    BoeStageEvent = apps.get_model("scenarios", "BoeStageEvent")
    for declaration in BoeDeclaration.objects.filter(status="accepted", bills__isnull=False).distinct():
        if declaration.stage_events.filter(name="Accept Assessment").exists():
            continue
        event = BoeStageEvent.objects.create(
            declaration=declaration, process="Assessed", name="Accept Assessment", created_by_id=declaration.owner_id,
        )
        accepted_at = declaration.bills.order_by("issued_at").values_list("issued_at", flat=True).first()
        BoeStageEvent.objects.filter(pk=event.pk).update(created_at=accepted_at)


class Migration(migrations.Migration):

    dependencies = [("scenarios", "0070_boe_payment_undo_fields")]

    operations = [migrations.RunPython(add_accept_events, migrations.RunPython.noop)]
