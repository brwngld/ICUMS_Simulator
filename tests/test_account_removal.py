"""Removing a student: deactivate, withdraw, remove, and Delete for good (Bernard, 2026-12-22)."""
import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from accounts.removal import DELETE_PHRASE
from audit.models import AuditEvent
from hybrid.models import DemonstrationSession
from onboarding.models import Enrolment
from scenarios.models import UcrDeclaration
from tests.demonstration_world import demo_ucr, ordinary_ucr, programme_version, recording

User = get_user_model()


@pytest.fixture
def admin_client(client, db):
    client.force_login(User.objects.create_superuser(username="removal-admin", email="removal-admin@example.test", password="x"))
    return client


def _student(username="removal-student"):
    student = User.objects.create_user(username=username, email=f"{username}@example.test", password="x")
    Enrolment.objects.create(student=student, programme_version=programme_version(username, "published"))
    return student


def _action(client, action, *users):
    return client.post(reverse("admin:accounts_user_changelist"), {"action": action, "_selected_action": [user.pk for user in users]})


@pytest.mark.django_db
def test_remove_student_withdraws_and_deactivates_keeping_history(admin_client):
    student = _student()
    ordinary_ucr(student)
    _action(admin_client, "remove_students", student)
    student.refresh_from_db()
    assert not student.is_active
    assert set(Enrolment.objects.filter(student=student).values_list("status", flat=True)) == {"withdrawn"}
    assert UcrDeclaration.objects.filter(owner=student).exists()
    assert AuditEvent.objects.filter(action_code="user.deactivated", target_id=str(student.pk)).exists()


@pytest.mark.django_db
def test_deactivate_and_withdraw_on_their_own(admin_client):
    student = _student()
    _action(admin_client, "withdraw_from_courses", student)
    student.refresh_from_db()
    assert student.is_active and Enrolment.objects.get(student=student).status == "withdrawn"
    _action(admin_client, "deactivate_accounts", student)
    student.refresh_from_db()
    assert not student.is_active


@pytest.mark.django_db
def test_delete_for_good_needs_both_confirmations(admin_client):
    student = _student()
    world = recording("removal-demo", instructor=student)  # the account made a demonstration recording
    demo_ucr(world["session"])
    ordinary_ucr(student)
    url = reverse("admin:accounts_user_delete_for_good", args=(student.pk,))
    # Django's delete pages lead here; "Delete selected" is gone.
    assert admin_client.get(reverse("admin:accounts_user_delete", args=(student.pk,))).url == url
    assert "delete_selected" not in admin_client.get(reverse("admin:accounts_user_changelist")).content.decode()
    page = admin_client.get(url).content.decode()
    assert "This cannot be undone" in page and "Confirmation 1 of 2" in page and "Demonstration recordings and their records" in page
    # A wrong phrase, then a wrong username, delete nothing.
    assert "exactly as shown" in admin_client.post(url, {"phrase": "delete me"}).content.decode()
    assert "Confirmation 2 of 2" in admin_client.post(url, {"phrase": DELETE_PHRASE}).content.decode()
    assert "does not match" in admin_client.post(url, {"phrase": DELETE_PHRASE, "username": "someone-else"}).content.decode()
    assert User.objects.filter(pk=student.pk).exists()
    response = admin_client.post(url, {"phrase": DELETE_PHRASE, "username": student.username})
    assert response.url == reverse("admin:accounts_user_changelist")
    assert not User.objects.filter(pk=student.pk).exists()
    assert not DemonstrationSession.objects.filter(pk=world["session"].pk).exists()
    assert not UcrDeclaration.all_objects.filter(owner_id=student.pk).exists()
    assert AuditEvent.objects.filter(action_code="user.deleted_for_good", target_id=str(student.pk)).exists()


@pytest.mark.django_db
def test_an_account_that_wrote_about_others_is_kept(admin_client):
    from scenarios.models import CargoManifest

    author = _student("removal-author")
    from datetime import date

    CargoManifest.objects.create(number="26MAE999001", carrier_code="MAE", vessel_name="MV Sample Star", voyage_no="001", port_of_loading="CNSHA",
                                 port_of_discharge="GHTEM", customs_office="TMA1", estimated_arrival=date(2026, 12, 20), carrier="Sample Line", created_by=author)
    url = reverse("admin:accounts_user_delete_for_good", args=(author.pk,))
    assert "cannot be deleted" in admin_client.get(url).content.decode()
    admin_client.post(url, {"phrase": DELETE_PHRASE, "username": author.username})
    assert User.objects.filter(pk=author.pk).exists()
