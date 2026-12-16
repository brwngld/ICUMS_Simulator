"""Start the editable guide (2026-12-16) from assistant/knowledge/app_guide.md, the guide the
assistant used until it moved to Advanced Admin. A guide that already has text is left alone."""
from pathlib import Path

from django.db import migrations

STARTING_GUIDE = Path(__file__).resolve().parent.parent / "knowledge" / "app_guide.md"


def seed(apps, schema_editor):
    guide = apps.get_model("assistant", "AssistantGuide")
    row, _ = guide.objects.get_or_create(pk=1)
    if not row.text.strip() and STARTING_GUIDE.exists():
        row.text = STARTING_GUIDE.read_text(encoding="utf-8")
        row.save(update_fields=["text"])


class Migration(migrations.Migration):
    dependencies = [("assistant", "0004_assistant_guide")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
