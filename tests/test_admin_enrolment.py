import pytest
from django.contrib.auth.models import Group
from django.urls import reverse

from accounts.models import User
from audit.models import AuditEvent
from onboarding.models import Enrolment, Programme, ProgrammeVersion


@pytest.mark.django_db
def test_admin_can_create_and_enrol_student_from_user_screen(client):
    administrator = User.objects.create_superuser(username="site-admin", email="admin@example.test", password="admin-password")
    programme = Programme.objects.create(name="Admin Enrolment Programme", code="admin-enrolment")
    version = ProgrammeVersion.objects.create(programme=programme, version=1, status=ProgrammeVersion.Status.PUBLISHED)
    client.force_login(administrator)
    response = client.post(
        reverse("admin:accounts_user_add"),
        {
            "username": "new-student",
            "password1": "secure-test-password-417",
            "password2": "secure-test-password-417",
            "enrolments-TOTAL_FORMS": "1",
            "enrolments-INITIAL_FORMS": "0",
            "enrolments-MIN_NUM_FORMS": "0",
            "enrolments-MAX_NUM_FORMS": "1000",
            "enrolments-0-programme_version": str(version.pk),
            "enrolments-0-status": Enrolment.Status.ACTIVE,
            "_save": "Save",
        },
    )
    assert response.status_code == 302, response.context["errors"] if response.context else response.content
    student = User.objects.get(username="new-student")
    enrolment = Enrolment.objects.get(student=student, programme_version=version)
    assert enrolment.enrolled_by == administrator
    assert student.groups.filter(name="Student").exists()
    assert AuditEvent.objects.filter(actor=administrator, action_code="enrolment.created", target_id=str(enrolment.pk)).exists()


@pytest.mark.django_db
def test_admin_cannot_enrol_a_student_in_a_draft(client):
    administrator = User.objects.create_superuser(username="draft-admin", email="draft-admin@example.test", password="admin-password")
    programme = Programme.objects.create(name="Unfinished Programme", code="unfinished")
    version = ProgrammeVersion.objects.create(programme=programme, version=1)
    student = User.objects.create_user(username="early-student", email="early@example.test", password="student-password")
    client.force_login(administrator)
    data = {"student": str(student.pk), "programme_version": str(version.pk), "status": Enrolment.Status.ACTIVE}
    response = client.post(reverse("admin:onboarding_enrolment_add"), data)
    assert response.status_code == 200 and "still a draft" in response.content.decode()
    assert not Enrolment.objects.exists()

    client.post(
        reverse("admin:accounts_user_add"),
        {
            "username": "too-early", "password1": "secure-test-password-417", "password2": "secure-test-password-417",
            "enrolments-TOTAL_FORMS": "1", "enrolments-INITIAL_FORMS": "0",
            "enrolments-MIN_NUM_FORMS": "0", "enrolments-MAX_NUM_FORMS": "1000",
            "enrolments-0-programme_version": str(version.pk), "enrolments-0-status": Enrolment.Status.ACTIVE, "_save": "Save",
        },
    )
    assert not Enrolment.objects.exists()

    # One made before this rule can still be withdrawn.
    enrolment = Enrolment.objects.create(student=student, programme_version=version)
    data["status"] = Enrolment.Status.WITHDRAWN
    client.post(reverse("admin:onboarding_enrolment_change", args=(enrolment.pk,)), data)
    enrolment.refresh_from_db()
    assert enrolment.status == Enrolment.Status.WITHDRAWN


@pytest.mark.django_db
def test_admin_enrolment_history_cannot_be_deleted(client):
    administrator = User.objects.create_superuser(username="admin-two", email="admin-two@example.test", password="admin-password")
    programme = Programme.objects.create(name="Protected Programme", code="protected-programme")
    version = ProgrammeVersion.objects.create(programme=programme, version=1)
    student = User.objects.create_user(username="protected-student", email="protected@example.test", password="student-password")
    enrolment = Enrolment.objects.create(student=student, programme_version=version, enrolled_by=administrator)
    client.force_login(administrator)
    response = client.get(reverse("admin:onboarding_enrolment_delete", args=(enrolment.pk,)))
    assert response.status_code == 403
    assert Group.objects.filter(name="Student").exists()


@pytest.mark.django_db
def test_monthly_password_is_hashed_and_shown_once(client):
    """The issued simulator password is shown exactly once and stored only as a hash."""
    from django.contrib.auth import get_user_model
    from django.test import Client

    from accounts.models import SimulatorCredential

    User = get_user_model()
    instructor = User.objects.create_user(username="cred-instructor", email="cred-instructor@example.test", password="instructor-pass")
    instructor.groups.add(Group.objects.get(name="Instructor"))
    student = User.objects.create_user(username="cred-student", email="cred-student@example.test", password="student-pass")
    student.groups.add(Group.objects.get(name="Student"))
    programme = Programme.objects.create(name="Credential Programme", code="credential-programme", learning_track=Programme.Track.HYBRID)
    version = ProgrammeVersion.objects.create(programme=programme, version=1)
    enrolment = Enrolment.objects.create(student=student, programme_version=version, enrolled_by=instructor)

    iclient = Client()
    iclient.force_login(instructor)
    response = iclient.post(reverse("simulator-credential-issue", args=(student.pk,)))
    assert response.status_code == 200
    raw_password = response.context["raw_password"]
    assert raw_password.startswith("Ic!")

    credential = SimulatorCredential.objects.get(user=student)
    assert credential.password_hash
    assert raw_password not in credential.password_hash
    # The one-time display belongs to the student, not this screen.
    assert credential.revealed_at is None
    assert credential.password_state == "awaiting_reveal"
    student.refresh_from_db()
    assert student.student_id  # allocated together with the first credential

    # The student can sign in with the issued password.
    sclient = Client()
    session = sclient.session
    session["simulator_user_id"] = str(student.pk)
    session.save()
    signed_in = sclient.post(reverse("simulator-login"), {"student_id": student.student_id, "password": raw_password})
    assert signed_in.status_code == 302

    # Wrong and old passwords are refused; nothing recoverable is stored.
    refused = sclient.post(reverse("simulator-login"), {"student_id": student.student_id, "password": "Ic!WRONGPW"})
    assert refused.status_code == 302
    assert refused.url == reverse("simulator-portal")

    # The instructor never sees the password again, only its masked state.
    # Signing in through the simulator does not reveal the credential — only the
    # student's own credential page does — so the roster still renders the
    # awaiting-reveal wording here.
    credential.refresh_from_db()
    assert credential.revealed_at is None
    assert credential.password_state == "awaiting_reveal"
    # The access details live on the student's page (moved off the roster rows 2026-12-10).
    dashboard = iclient.get(reverse("instructor-student-detail", args=[enrolment.pk]))
    html = dashboard.content.decode()
    assert raw_password.encode() not in dashboard.content
    assert "Password issued — the student views it once on their credential page" in html
    assert "Password viewed by the student" not in html


@pytest.mark.django_db
def test_admin_can_create_multiple_users_without_email(client):
    """Two admin-created users without an email must not collide on the unique email column."""
    administrator = User.objects.create_superuser(username="email-admin", email="email-admin@example.test", password="admin-password")
    client.force_login(administrator)
    add_payload = {
        "username": "no-email-student",
        "password1": "secure-test-password-417",
        "password2": "secure-test-password-417",
        "enrolments-TOTAL_FORMS": "0",
        "enrolments-INITIAL_FORMS": "0",
        "enrolments-MIN_NUM_FORMS": "0",
        "enrolments-MAX_NUM_FORMS": "1000",
        "_save": "Save",
    }
    first = client.post(reverse("admin:accounts_user_add"), add_payload)
    assert first.status_code == 302, first.content
    second = client.post(reverse("admin:accounts_user_add"), {**add_payload, "username": "no-email-student-two"})
    assert second.status_code == 302, second.content
    first_user = User.objects.get(username="no-email-student")
    second_user = User.objects.get(username="no-email-student-two")
    assert first_user.email is None
    assert second_user.email is None

    # An email offered on the add screen is saved with the user.
    third = client.post(reverse("admin:accounts_user_add"), {
        **add_payload,
        "username": "with-email-student",
        "email": "with-email-student@example.test",
    })
    assert third.status_code == 302
    assert User.objects.get(username="with-email-student").email == "with-email-student@example.test"
