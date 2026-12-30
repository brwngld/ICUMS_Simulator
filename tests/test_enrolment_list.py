"""The Enrolments page: one row per student, with their courses together."""
import re

import pytest
from django.urls import reverse

from accounts.models import User
from onboarding.models import Enrolment, Programme, ProgrammeVersion


@pytest.fixture
def page(client):
    client.force_login(User.objects.create_superuser(username="boss", email="boss@example.test", password="x"))
    return lambda **params: client.get(reverse("admin:onboarding_enrolment_changelist"), params)


def _version(name):
    programme = Programme.objects.create(name=name, code=name.lower())
    return ProgrammeVersion.objects.create(programme=programme, version=1, status="published")


def _student(username, *versions, **names):
    student = User.objects.create_user(username=username, password="x", **names)
    return [Enrolment.objects.create(student=student, programme_version=version) for version in versions]


def _names(response):
    return [e.student.username for e in response.context["cl"].result_list if e.first_of_student]


@pytest.mark.django_db
def test_a_student_with_two_courses_has_one_row(page):
    customs, logistics = _version("Customs"), _version("Logistics")
    first, _middle = _student("prince", customs), _student("daniel", customs)
    second = Enrolment.objects.create(student=first[0].student, programme_version=logistics)
    _student("zed", customs, first_name="Ama", last_name="Mensah")

    response = page()
    html = response.content.decode()
    table = html[html.index('id="result_list"'):html.index("</table>")]
    assert _names(response) == ["zed", "daniel", "prince"]  # sorted by the name shown: Ama Mensah first
    assert len(re.findall(r"<tbody", table)) == len(re.findall(r"</tbody>", table)) == 3
    assert table.count('rowspan="2"') == 1 and table.count("2 courses") == 1 and "1 courses" not in table
    for enrolment in (first[0], second):
        assert reverse("admin:onboarding_enrolment_change", args=(enrolment.pk,)) in table
    assert response.context["cl"].result_count == 4


@pytest.mark.django_db
def test_paging_keeps_a_students_courses_together(page):
    customs, logistics = _version("Customs"), _version("Logistics")
    for number in range(12):
        _student(f"s{number:02d}", customs, logistics)
    first, second = page(page_size=10), page(page_size=10, p=2)
    assert _names(first) == [f"s{n:02d}" for n in range(10)] and len(first.context["cl"].result_list) == 20
    assert _names(second) == ["s10", "s11"] and len(second.context["cl"].result_list) == 4
    assert page(page_size=10, p=9).status_code == 302


@pytest.mark.django_db
def test_filter_and_sorting_still_work(page):
    customs, logistics = _version("Customs"), _version("Logistics")
    _student("prince", customs, logistics)
    _student("daniel", customs)
    filtered = page(programme_version__id__exact=str(logistics.pk))
    assert _names(filtered) == ["prince"] and "2 courses" not in filtered.content.decode()
    assert _names(page(o="-1")) == ["prince", "daniel"]
    assert page(o="4").status_code == 200
    assert "result_list" not in page(status__exact="withdrawn").content.decode()
