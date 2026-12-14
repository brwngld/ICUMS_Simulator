from django.db import migrations


class Migration(migrations.Migration):
    """The undo fields moved to BoePaymentUndo in 0069."""

    dependencies = [("scenarios", "0069_boe_payment_undo")]

    operations = [
        migrations.RemoveField(
            model_name='boepayment',
            name='undo_reason',
        ),
        migrations.RemoveField(
            model_name='boepayment',
            name='undone_at',
        ),
        migrations.RemoveField(
            model_name='boepayment',
            name='undone_by',
        ),
    ]
