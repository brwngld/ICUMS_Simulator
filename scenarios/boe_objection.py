"""Objecting to a customs assessment (the Object button on the Assessment tab).

The declarant appeals the freight, the insurance or any item's valuation. The
objection waits at the instructor's Customs desk, where a reply issues the
assessment again. Officers cannot change values yet, so its figures stay.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .customs_process import CUSTOMS_STEPS

MAX_FILES = 10


def open_objection(declaration):
    """The objection customs has still to answer, or None."""
    return declaration.objections.filter(replied_at__isnull=True).first()


def submit_objection(declaration_id, user, answers, files):
    """Record an objection. ``answers`` is the posted form; raises ValidationError with the message to show."""
    from .models import BoeDeclaration, BoeObjection, BoeObjectionFile
    from .views import upload_is_allowed

    with transaction.atomic():
        declaration = BoeDeclaration.objects.select_for_update().get(pk=declaration_id)
        if declaration.status != BoeDeclaration.Status.ASSESSED:
            raise ValidationError("Only an assessed declaration can be objected to.")
        if open_objection(declaration):
            raise ValidationError("Customs has not answered your last objection yet.")
        count = len((declaration.assessment_figures or {}).get("items") or (declaration.form_data or {}).get("items") or [])
        appealed = [number for number in range(1, count + 1) if answers.get(f"valuation_{number}") == "appeal"]
        freight, insurance = (answers.get(name) == "appeal" for name in ("freight", "insurance"))
        opinion = str(answers.get("opinion") or "").strip()
        if not (freight or insurance or appealed):
            raise ValidationError("Choose Appeal for at least one line.")
        if not opinion:
            raise ValidationError("Enter your opinion.")
        if len(opinion) > BoeObjection.TEXT_LIMIT:
            raise ValidationError(f"Keep your opinion within {BoeObjection.TEXT_LIMIT} characters.")
        if len(files) > MAX_FILES or not all(upload_is_allowed(file) for file in files):
            raise ValidationError(f"Attach up to {MAX_FILES} files. Each must be a PDF, image, or Word file under 10 MB.")
        objection = BoeObjection.objects.create(
            declaration=declaration, freight=freight, insurance=insurance, valuation_items=appealed, opinion=opinion, created_by=user,
        )
        for file in files:
            BoeObjectionFile.objects.create(objection=objection, file=file, original_name=file.name[:255])
    return objection


def reply_to_objection(declaration_id, objection_id, user, reply):
    """Answer an objection and issue the assessment again."""
    from .models import BoeDeclaration, BoeObjection, BoeStageEvent

    reply = str(reply or "").strip()
    with transaction.atomic():
        declaration = BoeDeclaration.objects.select_for_update().get(pk=declaration_id)
        objection = open_objection(declaration)
        if objection is None or str(objection.pk) != str(objection_id):
            raise ValidationError("This objection was already answered.")
        if not reply:
            raise ValidationError("Enter your reply first.")
        if len(reply) > BoeObjection.TEXT_LIMIT:
            raise ValidationError(f"Keep your reply within {BoeObjection.TEXT_LIMIT} characters.")
        objection.reply, objection.replied_by, objection.replied_at = reply, user, timezone.now()
        objection.save(update_fields=("reply", "replied_by", "replied_at"))
        assessment = CUSTOMS_STEPS[-1]
        BoeStageEvent.objects.create(declaration=declaration, process=assessment.process, name=assessment.action, created_by=user)
