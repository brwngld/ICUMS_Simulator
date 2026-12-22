"""Several accounts per service provider (Bernard, 2026-12-19).

The one "Assigned to" account becomes the first of the provider's accounts; a
provider with no accounts is still shared with everyone.
"""

from django.conf import settings
from django.db import migrations, models


def owners_to_accounts(apps, schema_editor):
    Provider = apps.get_model("scenarios", "TrainingServiceProvider")
    for provider in Provider.objects.exclude(owner__isnull=True):
        provider.accounts.add(provider.owner_id)


def accounts_to_owners(apps, schema_editor):
    Provider = apps.get_model("scenarios", "TrainingServiceProvider")
    for provider in Provider.objects.all():
        first = provider.accounts.order_by("pk").first()
        if first:
            provider.owner = first
            provider.save(update_fields=("owner",))


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("scenarios", "0085_boe_officer_values"),
    ]

    operations = [
        migrations.AddField(
            model_name="trainingserviceprovider",
            name="accounts",
            field=models.ManyToManyField(blank=True, help_text="Choose the students and other accounts that work for this service provider. Leave empty to make this record available to everyone in the training simulator.", related_name="service_providers", to=settings.AUTH_USER_MODEL, verbose_name="Accounts"),
        ),
        migrations.RunPython(owners_to_accounts, accounts_to_owners),
        migrations.RemoveConstraint(model_name="trainingserviceprovider", name="unique_training_provider_per_owner"),
        migrations.RemoveConstraint(model_name="trainingserviceprovider", name="unique_admin_training_provider_code"),
        migrations.RemoveField(model_name="trainingserviceprovider", name="owner"),
    ]
