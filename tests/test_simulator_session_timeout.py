"""The simulator sign-in ends after 30 minutes without activity.

The signed-in top bar shows the countdown and a Reset that restarts it
(design/prototype/simulator-portal.html, "29:52 · Reset"); staff have
permanent simulator access and no countdown.
"""

import time

import pytest
from django.contrib.auth.models import Group
from django.urls import reverse

from accounts.models import SimulatorCredential, User, allocate_student_id
from scenarios.simulator_session import SEEN_KEY, SIMULATOR_IDLE_SECONDS


@pytest.fixture
def learner(db):
    user = User.objects.create_user(username="timeout-learner", email="tl@example.test", password="test-password", first_name="Tee")
    user.student_id = allocate_student_id("Tee")
    user.save()
    user.groups.add(Group.objects.get(name="Student"))
    credential, _ = SimulatorCredential.objects.get_or_create(user=user)
    credential.issue()
    return user


def _signed_in(client, user, idle_seconds=0):
    client.force_login(user)
    session = client.session
    session["simulator_user_id"] = str(user.pk)
    session[SEEN_KEY] = time.time() - idle_seconds
    session.save()
    return client


def test_a_signed_in_learner_sees_the_countdown_and_reset(client, learner):
    html = _signed_in(client, learner).get(reverse("simulator-portal")).content.decode()
    assert "data-session-seconds=" in html
    assert "data-session-reset" in html
    assert reverse("simulator-keepalive") in html
    # Signed in: the service areas, the sign-out and the share button.
    assert ">Cargo<" in html[html.index('<header class="sim-top">') : html.index("</header>")]
    assert "data-share" in html
    assert 'action="%s"' % reverse("simulator-logout") in html


def test_thirty_idle_minutes_end_the_simulator_sign_in(client, learner):
    _signed_in(client, learner, idle_seconds=SIMULATOR_IDLE_SECONDS + 5)
    html = client.get(reverse("simulator-portal")).content.decode()
    # Signed out again: the Login card is back and no countdown shows.
    assert "data-open-simulator-login" in html
    assert "data-session-seconds=" not in html
    assert "simulator_user_id" not in client.session
    # The learning account itself stays signed in.
    assert client.get(reverse("dashboard")).status_code == 200


def test_activity_and_reset_restart_the_countdown(client, learner):
    _signed_in(client, learner, idle_seconds=SIMULATOR_IDLE_SECONDS - 60)
    response = client.post(reverse("simulator-keepalive"))
    assert response.status_code == 200
    assert response.json()["seconds_left"] > SIMULATOR_IDLE_SECONDS - 5
    assert client.session["simulator_user_id"] == str(learner.pk)


def test_staff_have_no_countdown(client, db):
    staff = User.objects.create_user(username="timeout-staff", email="ts@example.test", password="x", is_staff=True)
    client.force_login(staff)
    html = client.get(reverse("simulator-portal")).content.decode()
    assert "data-session-seconds=" not in html
    assert "data-share" in html


def test_the_icums_service_centre_is_labelled_for_the_real_system_only(client, db):
    html = client.get(reverse("simulator-portal")).content.decode()
    assert "030-275-0140" in html and "059-692-1182" in html and "info@icums.gov.gh" in html
    assert html.count("For the real ICUMS system only") == html.count("ICUMS Service Centre")


def test_reset_works_with_the_token_the_chip_carries(db, learner):
    """The CSRF cookie is HttpOnly, so the page sends the token from the chip (2026-12-16)."""
    import re

    from django.test import Client

    client = _signed_in(Client(enforce_csrf_checks=True), learner, idle_seconds=SIMULATOR_IDLE_SECONDS - 60)
    html = client.get(reverse("simulator-portal")).content.decode()
    chip = re.search(r'<span class="session[^>]*data-session-seconds=[^>]*>', html).group(0)
    token = re.search(r'data-csrf="([^"]+)"', chip).group(1)
    assert client.post(reverse("simulator-keepalive")).status_code == 403
    response = client.post(reverse("simulator-keepalive"), HTTP_X_CSRFTOKEN=token)
    assert response.status_code == 200 and response.json()["seconds_left"] > SIMULATOR_IDLE_SECONDS - 5
