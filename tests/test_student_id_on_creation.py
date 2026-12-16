"""Every student gets a Student ID as soon as they are one (2026-12-16), however the account was made."""
import re

import pytest
from django.contrib.auth.models import Group

from accounts.models import User
from onboarding.models import Enrolment, Programme, ProgrammeVersion

STUDENT_ID = re.compile(r"^[A-Z]{4}\d{5}/\d{2}$")


@pytest.mark.django_db
def test_a_student_added_to_the_student_group_gets_an_id():
    user = User.objects.create_user(username="admin-made", email="admin-made@example.test", password="x", first_name="Ama")
    assert user.student_id is None
    user.groups.add(Group.objects.get_or_create(name="Student")[0])
    user.refresh_from_db()
    assert STUDENT_ID.match(user.student_id) and user.student_id.startswith("AMAX")

    other = User.objects.create_user(username="group-side", email="group-side@example.test", password="x", first_name="Kofi")
    Group.objects.get(name="Student").user_set.add(other)
    other.refresh_from_db()
    assert STUDENT_ID.match(other.student_id) and other.student_id != user.student_id


@pytest.mark.django_db
def test_an_enrolled_user_gets_an_id_and_an_existing_id_is_kept():
    instructor = User.objects.create_user(username="enrol-instructor", email="enrol-instructor@example.test", password="x", is_staff=True)
    version = ProgrammeVersion.objects.create(programme=Programme.objects.create(name="Id Programme", code="id-programme"),
                                              version=1, status=ProgrammeVersion.Status.PUBLISHED)
    student = User.objects.create_user(username="enrolled", email="enrolled@example.test", password="x", first_name="Esi")
    Enrolment.objects.create(student=student, programme_version=version, enrolled_by=instructor)
    student.refresh_from_db()
    assert STUDENT_ID.match(student.student_id)

    kept = student.student_id
    student.groups.add(Group.objects.get_or_create(name="Student")[0])
    student.refresh_from_db()
    assert student.student_id == kept

    # Other group memberships give no ID.
    staff = User.objects.create_user(username="staff-only", email="staff-only@example.test", password="x")
    staff.groups.add(Group.objects.get_or_create(name="Instructor")[0])
    staff.refresh_from_db()
    assert staff.student_id is None
