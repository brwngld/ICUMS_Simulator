"""Sign-in idle timeout (2026-12-16): 30 idle minutes sign you out, any request is activity, Reset
gives 60 minutes once, and the status check is not activity."""
import time

import pytest
from django.urls import reverse

from accounts.idle_session import EXTENDED_SECONDS, IDLE_SECONDS, LIMIT_KEY, SEEN_KEY
from accounts.models import User


@pytest.fixture
def person(client, db):
    user = User.objects.create_user(username="idle-person", email="idle-person@example.test", password="x", is_staff=True)
    client.force_login(user)
    client.get(reverse("account-settings"))
    return user


def _age(client, seconds):
    store = client.session
    store[SEEN_KEY] = time.time() - seconds
    store.save()


@pytest.mark.django_db
def test_the_header_shows_the_countdown_after_the_bell(client, person):
    page = client.get(reverse("account-notifications")).content.decode()
    assert "data-account-session" in page and "30:00" in page
    assert page.index('aria-label="Notifications') < page.index("data-account-session")


@pytest.mark.django_db
def test_thirty_idle_minutes_sign_you_out(client, person):
    _age(client, IDLE_SECONDS + 5)
    response = client.get(reverse("account-settings"))
    assert response.status_code == 302 and "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_activity_restarts_and_status_does_not(client, person):
    _age(client, IDLE_SECONDS - 60)
    left = client.get(reverse("account-session-status")).json()["seconds_left"]
    assert 0 < left <= 60  # the check itself is not activity
    client.get(reverse("account-settings"))
    assert client.get(reverse("account-session-status")).json()["seconds_left"] > IDLE_SECONDS - 5


@pytest.mark.django_db
def test_reset_gives_sixty_minutes_once(client, person):
    assert client.post(reverse("account-session-extend")).json()["seconds_left"] == EXTENDED_SECONDS
    _age(client, IDLE_SECONDS + 60)  # past 30, inside 60: still signed in
    assert client.get(reverse("account-session-status")).json()["seconds_left"] > 0
    client.get(reverse("account-settings"))
    assert client.session[LIMIT_KEY] == IDLE_SECONDS  # the next activity goes back to 30
