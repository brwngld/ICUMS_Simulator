"""Copying a database (loaddata) must not act as if students were just enrolled."""
import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command

from accounts.models import Notification
from onboarding.models import Enrolment, Programme, ProgrammeVersion


@pytest.mark.django_db
def test_loading_an_enrolment_sends_no_new_notification(tmp_path):
    student = get_user_model().objects.create_user(username="ama", password="x")
    programme = Programme.objects.create(name="Course", code="course", learning_track="theory")
    version = ProgrammeVersion.objects.create(programme=programme, version=1, status="published")
    Enrolment.objects.create(student=student, programme_version=version)
    assert Notification.objects.count() == 1
    student.refresh_from_db()
    student_id = student.student_id

    copy = tmp_path / "copy.json"
    call_command("dumpdata", "accounts", "onboarding", natural_foreign=True, natural_primary=True, output=str(copy))
    Enrolment.objects.all().delete()
    get_user_model().objects.all().delete()
    ProgrammeVersion.objects.all().delete()
    Programme.objects.all().delete()
    assert not Enrolment.objects.exists() and not Notification.objects.exists()

    call_command("loaddata", str(copy), verbosity=0)
    assert Enrolment.objects.count() == 1
    assert Notification.objects.count() == 1
    assert get_user_model().objects.get(username="ama").student_id == student_id
