"""Admin landing, View site, Advanced Admin link, and portal breadcrumbs.

Covers the admin/portal separation: administrators sign in to the Unfold
admin dashboard, reach the portal through "View site" with their own
session and an "Advanced Admin" sidebar link back, and students/tutors
never see that link.
"""
import re

import pytest
from django.contrib.auth.models import Group
from django.urls import reverse

from accounts.models import User
from onboarding.models import DisclaimerAcceptance, DisclaimerVersion, Enrolment, Programme, ProgrammeVersion


@pytest.fixture
def disclaimer(db):
    return DisclaimerVersion.objects.create(version=1, title="Training notice", body="This is not official ICUMS.", is_current=True)


def _accept(user, disclaimer):
    DisclaimerAcceptance.objects.get_or_create(user=user, disclaimer=disclaimer)


@pytest.fixture
def student(db, disclaimer):
    user = User.objects.create_user(username="portal-student", email="student@example.test", password="test-password")
    user.groups.add(Group.objects.get(name="Student"))
    _accept(user, disclaimer)
    return user


@pytest.fixture
def tutor(db, disclaimer):
    user = User.objects.create_user(username="portal-tutor", email="tutor@example.test", password="test-password", is_staff=True)
    user.groups.add(Group.objects.get(name="Instructor"))
    _accept(user, disclaimer)
    return user


@pytest.fixture
def admin_user(db, disclaimer):
    user = User.objects.create_superuser(username="portal-admin", email="admin@example.test", password="test-password")
    _accept(user, disclaimer)
    return user


@pytest.fixture
def programme(db):
    programme = Programme.objects.create(name="Separation Programme", code="separation")
    ProgrammeVersion.objects.create(programme=programme, version=1, status=ProgrammeVersion.Status.PUBLISHED)
    return programme


def test_admin_login_lands_on_admin_dashboard(client, admin_user):
    response = client.post(reverse("login"), {"username": "portal-admin", "password": "test-password"})
    assert response.status_code == 302
    assert response.url == reverse("admin:index")


def test_student_login_lands_on_portal_dashboard(client, student):
    response = client.post(reverse("login"), {"username": "portal-student", "password": "test-password"})
    assert response.status_code == 302
    assert response.url == reverse("dashboard")


def test_login_honours_explicit_next_for_staff(client, admin_user):
    response = client.post(reverse("login") + "?next=/accounts/password-change/", {"username": "portal-admin", "password": "test-password"})
    assert response.status_code == 302
    assert response.url == "/accounts/password-change/"


def test_view_site_link_present_for_admin(client, admin_user):
    client.force_login(admin_user)
    response = client.get(reverse("admin:index"))
    assert response.status_code == 200
    assert b"View site" in response.content
    assert 'href="/"' in response.content.decode()


def test_admin_portal_sidebar_shows_student_navigation_and_advanced_admin(client, admin_user, programme):
    client.force_login(admin_user)
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    content = response.content.decode()
    assert "Advanced Admin" in content
    assert "Practise in simulator" in content
    # The admin changelist navigation must not leak into the portal.
    assert "Simulator credentials" not in content


def test_admin_pages_keep_admin_navigation(client, admin_user):
    client.force_login(admin_user)
    response = client.get(reverse("admin:index"))
    content = response.content.decode()
    assert "Advanced Admin" not in content
    assert "Simulator credentials" in content


def test_student_never_sees_advanced_admin(client, student, programme):
    client.force_login(student)
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    assert "Advanced Admin" not in response.content.decode()


def test_tutor_never_sees_advanced_admin(client, tutor, programme):
    client.force_login(tutor)
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    assert "Advanced Admin" not in response.content.decode()


def test_non_staff_tutor_sees_full_header(client, tutor, programme):
    """Regression: tutors in the Instructor group are not Django staff;
    unfold's has_permission gate used to leave their header bar empty —
    no title, no sidebar toggle, no environment badge."""
    client.force_login(tutor)
    response = client.get(reverse("dashboard"))
    html = response.content.decode()
    assert "sidebarToggle" in html          # hide/show control
    assert "Dashboard" in html              # header title
    assert "TRAINING SIMULATOR — NOT OFFICIAL ICUMS" in html   # environment badge


def test_student_sees_full_header(client, student, programme):
    client.force_login(student)
    response = client.get(reverse("dashboard"))
    html = response.content.decode()
    assert "sidebarToggle" in html
    assert "Dashboard" in html


def test_student_sidebar_uses_my_learning_hierarchy(client, student, programme):
    """Student learning destinations use the Clear Desk learner sidebar."""
    client.force_login(student)
    response = client.get(reverse("dashboard"))
    html = response.content.decode()
    sidebar = html[html.index('class="cd cd-learner-nav"') :]
    for label in ("Home", "Learn", "Practise in simulator", "Assessments", "Training record"):
        assert f"{label}<" in sidebar, label
    assert reverse("roadmap") in sidebar
    assert reverse("simulator-portal") in sidebar
    assert "Theory builder" not in html
    assert "Practical/Theory builder" not in html
    assert "Instructor<" not in html


def test_tutor_sidebar_lists_learning_hierarchy(client, tutor, programme):
    client.force_login(tutor)
    response = client.get(reverse("dashboard"))
    html = response.content.decode()
    sidebar = html[html.index('class="cd cd-learner-nav"') :]
    assert "Learn<" in sidebar
    assert "Practise in simulator<" in sidebar
    # Tutors have instructor access, so their tools follow the learner items.
    assert "Theory &amp; Practical builder" in sidebar


def test_student_cannot_reach_admin_changelist(client, student):
    client.force_login(student)
    response = client.get(reverse("admin:audit_auditevent_changelist"))
    assert response.status_code in (302, 403)


def test_instructor_student_detail_breadcrumb(client, tutor, student, programme):
    from onboarding.models import Enrolment

    # The roster only shows the enrolments this instructor created.
    enrolment = Enrolment.objects.create(student=student, programme_version=ProgrammeVersion.objects.first(), enrolled_by=tutor)
    tutor.groups.add(Group.objects.get(name="Instructor"))
    client.force_login(tutor)
    response = client.get(reverse("instructor-student-detail", args=[enrolment.pk]))
    assert response.status_code == 200
    content = response.content.decode()
    assert 'href="/instructor/"' in content
    assert "Instructor" in content
    assert student.get_full_name() in content or student.username in content


def test_dashboard_has_no_breadcrumb_trail(client, student, programme):
    client.force_login(student)
    response = client.get(reverse("dashboard"))
    content = response.content.decode()
    # Top-level pages keep a plain title like the admin overview.
    assert "breadcrumbs" not in response.context or response.context["breadcrumbs"] == []


def test_course_builder_detail_renders_full_shell(client, tutor, student, programme):
    """Regression: this page once rendered without the admin chrome context,
    which left the header (sidebar toggle, breadcrumbs) empty."""
    from learning.models import Module
    from onboarding.models import Enrolment

    version = ProgrammeVersion.objects.filter(status=ProgrammeVersion.Status.DRAFT).first() or ProgrammeVersion.objects.create(
        programme=programme, version=2, status=ProgrammeVersion.Status.DRAFT
    )
    Module.objects.create(programme_version=version, code="draft-module", title="Draft Module", order=1)
    enrolment = Enrolment.objects.create(student=student, programme_version=ProgrammeVersion.objects.first())
    client.force_login(tutor)
    response = client.get(reverse("course-builder-detail", args=[version.pk]))
    assert response.status_code == 200
    html = response.content.decode()
    assert "sidebarToggle" in html                      # sidebar hide/show control
    assert 'href="/instructor/"' in html                # breadcrumb trail
    assert version.programme.name in html
    assert "Theory builder" in html
    assert response.context["breadcrumbs"], "expected a breadcrumb trail"


def test_instructor_pages_use_the_instructor_sidebar(client, tutor, programme):
    """Instructor pages get the sidebar and top bar of
    design/prototype/instructor-dashboard.html (icons and Back to learning from
    instructor-sidebar.html), not the learner sidebar."""
    client.force_login(tutor)
    html = client.get(reverse("instructor-dashboard")).content.decode()
    sidebar = html[html.index('class="cd cd-learner-nav cd-instructor-nav"') :]
    for label in ("Student progress", "Theory builder", "Theory &amp; Practical builder", "Students", "Reference Library", "Open simulator"):
        assert f"{label}</a>" in sidebar, label
    assert re.search(rf'href="{reverse("instructor-dashboard")}" aria-current="page"><svg class="icon"[^>]*>.*?</svg>Student progress<', sidebar)
    # Every link carries an icon, and the foot leads back to the learner side.
    assert sidebar.count('<svg class="icon"') >= 6
    assert re.search(rf'class="nav-link nav-back" href="{reverse("dashboard")}"><svg[^>]*>.*?</svg>Back to learning</a>', sidebar)
    assert "Practise in simulator" not in html
    assert "<small>Instructor workspace</small>" in html

    html = client.get(reverse("hybrid-builder")).content.decode()
    assert re.search(rf'href="{reverse("hybrid-builder")}" aria-current="page"><svg[^>]*>.*?</svg>Theory &amp; Practical builder<', html)


def test_admin_search_only_lives_in_advanced_admin(client, admin_user, programme):
    """The sidebar search box and the Ctrl+K search window search admin
    records, so they appear in Advanced Admin only, not on learner or
    instructor pages."""
    client.force_login(admin_user)
    for url in (reverse("dashboard"), reverse("instructor-dashboard")):
        html = client.get(url).content.decode()
        assert 'id="search-input-command"' not in html, url
        assert "Search apps and models" not in html, url
    html = client.get(reverse("admin:index")).content.decode()
    assert 'id="search-input-command"' in html
    assert "Search apps and models" in html
