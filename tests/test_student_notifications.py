"""Students are told when they are enrolled and when their simulator access is issued, renewed or reset (2026-12-16)."""
from datetime import timedelta

import pytest
from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import timezone

from accounts.models import Notification, SimulatorCredential, User
from onboarding.models import Enrolment, Programme, ProgrammeVersion


@pytest.fixture
def setup(db):
    instructor = User.objects.create_user(username="note-instructor", email="note-instructor@example.test", password="x")
    instructor.groups.add(Group.objects.get_or_create(name="Instructor")[0])
    student = User.objects.create_user(username="note-student", email="note-student@example.test", password="x")
    student.groups.add(Group.objects.get_or_create(name="Student")[0])
    version = ProgrammeVersion.objects.create(programme=Programme.objects.create(name="Notice Programme", code="notice-programme"),
                                              version=1, status=ProgrammeVersion.Status.PUBLISHED)
    Enrolment.objects.create(student=student, programme_version=version, enrolled_by=instructor)
    return instructor, student


def _titles(student):
    return list(Notification.objects.filter(recipient=student).order_by("created_at").values_list("title", flat=True))


@pytest.mark.django_db
def test_enrolment_tells_the_student(setup):
    _, student = setup
    note = Notification.objects.get(recipient=student)
    assert note.title == "You are enrolled in Notice Programme" and note.url == reverse("dashboard")


@pytest.mark.django_db
def test_issue_renew_and_reset_each_tell_the_student(client, setup):
    instructor, student = setup
    client.force_login(instructor)
    url = reverse("simulator-credential-issue", args=[student.pk])
    client.post(url)
    client.post(url)
    SimulatorCredential.objects.filter(user=student).update(expires_at=timezone.now() - timedelta(days=1))
    client.post(url)
    assert _titles(student)[1:] == [
        "Your simulator access is ready",
        "Your simulator password was reset",
        "Your simulator access was renewed",
    ]
    assert Notification.objects.filter(recipient=student, url=reverse("account-credential")).count() == 3
