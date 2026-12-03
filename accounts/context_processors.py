def role_context(request):
    if not request.user.is_authenticated:
        return {"can_access_instructor_portal": False, "can_access_practical": False, "has_active_enrolment": False}
    from progress.models import ProgrammeProgress

    has_active_enrolment = request.user.enrolments.filter(status="active").exists()

    return {
        "can_access_instructor_portal": request.user.is_superuser
        or request.user.groups.filter(name__in=("Instructor", "Administrator")).exists(),
        "can_access_practical": ProgrammeProgress.objects.filter(
            enrolment__student=request.user,
            enrolment__status="active",
            orientation_completed_at__isnull=False,
        ).exists(),
        "has_active_enrolment": has_active_enrolment,
    }


def simulator_review(request):
    """Staff review mode: the student whose simulator work is being viewed (view-only)."""
    if not request.user.is_authenticated or not request.user.is_staff:
        return {"review_target": None}
    from django.contrib.auth import get_user_model

    target_id = request.session.get("simulator_review_user_id")
    if not target_id:
        return {"review_target": None}
    target = get_user_model().objects.filter(pk=target_id).first()
    return {"review_target": target}


def account_menu(request):
    """The account menu's unread-notification badge count, for any signed-in role,
    and the student sidebar's simulator-access state."""
    if not request.user.is_authenticated:
        return {"unread_notifications": 0, "sidebar_access": None}
    return {
        "unread_notifications": request.user.notifications.filter(read_at__isnull=True).count(),
        "sidebar_access": sidebar_access(request),
    }


# A credential this close to its end shows the warning card, not the quiet line.
ACCESS_EXPIRY_WARNING_DAYS = 7


def sidebar_access(request):
    """The simulator-access card in the student sidebar (Clear Desk design).

    Only learners' portal pages carry it: the admin, instructor and simulator
    pages have their own sidebars. States: not_issued, active (one quiet line),
    expiring (within ACCESS_EXPIRY_WARNING_DAYS), expired.
    """
    from datetime import timedelta

    from django.utils import timezone

    from accounts.models import SimulatorCredential
    from core.admin_dashboard import SIMULATOR_PATH_PREFIXES

    path = request.path
    if path.startswith("/admin/") or path.startswith(SIMULATOR_PATH_PREFIXES) or path.startswith("/instructor"):
        return None
    # Learners only: an enrolment, or a student ID before the first enrolment
    # (the old dashboard showed the access card on the same condition).
    if not (getattr(request.user, "student_id", None) or request.user.enrolments.exists()):
        return None
    credential = SimulatorCredential.objects.filter(user=request.user).first()
    if not credential or not credential.issued_at:
        return {"state": "not_issued", "credential": credential}
    now = timezone.now()
    if not credential.expires_at or credential.expires_at <= now:
        return {"state": "expired", "credential": credential}
    if credential.expires_at - now <= timedelta(days=ACCESS_EXPIRY_WARNING_DAYS):
        return {"state": "expiring", "credential": credential, "days_left": (credential.expires_at - now).days}
    return {"state": "active", "credential": credential}
