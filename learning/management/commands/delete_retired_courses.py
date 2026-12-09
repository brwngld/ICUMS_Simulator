"""Delete retired theory courses that were only ever test data (2026-12-09).

Retiring a course keeps what learners did in it, which is right for real
courses, so the app has no button for this. Use the command for test courses
only: it removes the retired version, its content, and every learner record
inside it (enrolments, progress, attempts). Learner accounts are kept.

Without --delete it only lists what would be removed.

    python manage.py delete_retired_courses <version id> [<version id> ...] [--delete]
"""
from collections import Counter, defaultdict

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import ProtectedError, RestrictedError

from learning.models import Module
from onboarding.models import Programme, ProgrammeVersion


class _DryRun(Exception):
    pass


def _purge(queryset, removed, depth=0):
    """Delete the rows, first deleting whatever protects them."""
    if depth > 30:
        raise CommandError("Stopped: the records protecting this course go deeper than expected.")
    for _attempt in range(50):
        try:
            with transaction.atomic():
                _total, per_model = queryset.delete()
            for label, count in per_model.items():
                removed[label] += count
            return
        except (ProtectedError, RestrictedError) as error:
            blockers = getattr(error, "protected_objects", None) or getattr(error, "restricted_objects", ())
        grouped = defaultdict(set)
        for obj in blockers:
            grouped[type(obj)].add(obj.pk)
        for model, pks in grouped.items():
            if model is ProgrammeVersion or model is Programme:
                raise CommandError(f"Stopped: another course ({model.__name__}) depends on this one.")
            _purge(model._base_manager.filter(pk__in=pks), removed, depth + 1)
    raise CommandError("Stopped: could not clear the records protecting this course.")


class Command(BaseCommand):
    help = "Delete retired theory courses that were test data, with their learner records."

    def add_arguments(self, parser):
        parser.add_argument("version_ids", nargs="+", help="ProgrammeVersion ids of retired theory courses.")
        parser.add_argument("--delete", action="store_true", help="Delete for real. Without it, only list what would go.")

    def handle(self, *args, version_ids, delete, **options):
        versions = list(
            ProgrammeVersion.objects.filter(pk__in=version_ids).select_related("programme")
        )
        if len(versions) != len(set(version_ids)):
            raise CommandError("Some ids are not courses.")
        for version in versions:
            if version.status != ProgrammeVersion.Status.RETIRED:
                raise CommandError(f"“{version.programme.name}” v{version.version} is not retired.")
            if version.programme.learning_track != Programme.Track.THEORY:
                raise CommandError(f"“{version.programme.name}” is not a theory course.")

        removed = Counter()
        try:
            with transaction.atomic():
                for version in versions:
                    self.stdout.write(f"{version.programme.name} · version {version.version}")
                    Module.objects.filter(programme_version=version).update(prerequisite=None)
                    _purge(ProgrammeVersion.objects.filter(pk=version.pk), removed)
                    programme = version.programme
                    if not programme.versions.exists():
                        _purge(Programme.objects.filter(pk=programme.pk), removed)
                if not delete:
                    raise _DryRun
        except _DryRun:
            pass

        for label, count in sorted(removed.items()):
            if count:
                self.stdout.write(f"  {label}: {count}")
        if delete:
            self.stdout.write(self.style.SUCCESS("Deleted."))
        else:
            self.stdout.write("Nothing deleted. Run again with --delete to delete these.")
