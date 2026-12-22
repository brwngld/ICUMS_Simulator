"""Removing a student (Bernard, 2026-12-22).

Three gentle ways, which keep the person's training history:
- ``deactivate``: the account can no longer sign in;
- ``withdraw``: every active or paused enrolment becomes Withdrawn;
- ``remove_student``: both.

And one that does not: ``delete_for_good`` deletes the account and everything
that belongs to it (enrolments and their attempts, disclaimer acceptances, the
person's demonstration recordings and their records). Records the person wrote
*about other people* - evaluation revisions, feedback, cargo manifests,
completion approvals - are not theirs to take away, so an account that has
any cannot be deleted (``blockers``).
"""

from django.db import transaction
from django.db.models import ProtectedError

from audit.models import AuditEvent
from onboarding.models import Enrolment

#: Two confirmations for Delete for good: this phrase, then the account's username.
DELETE_PHRASE = "Delete me for good"


def _audit(actor, action_code, user, summary):
    AuditEvent.objects.create(actor=actor, action_code=action_code, target_type="user", target_id=str(user.pk), summary=summary)


def deactivate(user, actor):
    if not user.is_active:
        return False
    user.is_active = False
    user.save(update_fields=("is_active",))
    _audit(actor, "user.deactivated", user, f"{user} was deactivated.")
    return True


def withdraw(user, actor):
    """Withdraw every enrolment that is not already finished or withdrawn; returns how many."""
    open_rows = Enrolment.objects.filter(student=user).exclude(status__in=(Enrolment.Status.WITHDRAWN, Enrolment.Status.COMPLETED))
    count = 0
    for enrolment in open_rows:
        previous = enrolment.status
        enrolment.status = Enrolment.Status.WITHDRAWN
        enrolment.save(update_fields=("status",))
        AuditEvent.objects.create(actor=actor, action_code="enrolment.status_changed", target_type="enrolment", target_id=str(enrolment.pk),
                                  summary=f"Enrolment status changed from {previous} to withdrawn.")
        count += 1
    return count


def remove_student(user, actor):
    with transaction.atomic():
        withdrawn = withdraw(user, actor)
        deactivate(user, actor)
    return withdrawn


def blockers(user):
    """Records this person wrote about others; while any exist the account is kept."""
    from evaluations.models import EvaluationRevision, InstructorFeedback
    from reports.models import CompletionRecord
    from scenarios.models import CargoManifest

    found = []
    for label, rows in (
        ("evaluation revisions written", EvaluationRevision.objects.filter(instructor=user)),
        ("practical feedback written", InstructorFeedback.objects.filter(instructor=user)),
        ("cargo manifests created", CargoManifest.objects.filter(created_by=user)),
        ("completions approved", CompletionRecord.objects.filter(approved_by=user)),
    ):
        count = rows.count()
        if count:
            found.append(f"{count} {label}")
    return found


def what_goes(user):
    """What Delete for good takes with it, for the warning page."""
    from hybrid.models import DemonstrationSession
    from onboarding.models import DisclaimerAcceptance
    from scenarios.models import BoeDeclaration, UcrDeclaration

    return [(label, count) for label, count in (
        ("Course enrolments, with their progress, attempts and results", Enrolment.objects.filter(student=user).count()),
        ("Demonstration recordings and their records", DemonstrationSession.objects.filter(instructor=user).count()),
        ("UCR declarations", UcrDeclaration.all_objects.filter(owner=user).count()),
        ("BOE declarations", BoeDeclaration.all_objects.filter(owner=user).count()),
        ("Disclaimer acceptances", DisclaimerAcceptance.objects.filter(user=user).count()),
    ) if count]


class DeleteRefused(Exception):
    pass


def _purge(obj, depth=0):
    """Delete ``obj`` and, first, whatever of this person's still protects it."""
    if depth > 12:
        raise DeleteRefused("The account's records are linked too deeply to delete safely.")
    for _ in range(50):
        try:
            obj.delete()
            return
        except ProtectedError as error:
            for protected in list(error.protected_objects):
                _purge(protected, depth + 1)
    raise DeleteRefused("The account's records could not all be deleted.")


def delete_for_good(user, actor):
    """Delete the account and everything that is its own. Raises DeleteRefused, changing nothing."""
    from hybrid.demonstrations import _delete_demonstration_records
    from hybrid.models import DemonstrationEvent, DemonstrationSession
    from onboarding.models import DisclaimerAcceptance

    found = blockers(user)
    if found:
        raise DeleteRefused("This account wrote records about other people (" + ", ".join(found) + "), so it cannot be deleted. Deactivate it instead.")
    label, pk = str(user), str(user.pk)
    with transaction.atomic():
        for session in DemonstrationSession.objects.filter(instructor=user):
            DemonstrationEvent.objects.filter(session=session).delete()
            _delete_demonstration_records(session)
            _purge(session)
        for enrolment in Enrolment.objects.filter(student=user):
            _purge(enrolment)
        DisclaimerAcceptance.objects.filter(user=user).delete()
        _purge(user)
        AuditEvent.objects.create(actor=actor, action_code="user.deleted_for_good", target_type="user", target_id=pk,
                                  summary=f"{label} and all of their records were deleted for good.")
