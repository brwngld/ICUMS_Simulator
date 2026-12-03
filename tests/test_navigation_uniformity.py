"""Regression tests: the simulator navigation (Clear Desk shell,
templates/core/base_simulator.html; design/prototype/simulator-*.html).

- The top bar: the CTS logo, the service areas, the training-notice chip and
  the sign-in / sign-out control — one bar on every simulator page, active
  state following the current area. The page's own title and breadcrumb sit
  in the page bar below it.
- The left sidebar: each area's pages see only their own menu tree (the
  original section and leaf labels). The workspace home and the logged-out
  explainer carry no area tree, and until simulator access is granted the
  home sidebar leads with the way in.
- The service areas are only navigable with simulator access, so a reader
  without it is offered only More Information in the top bar.
- A visitor (not signed in) gets the top bar but no sidebar.
"""

import re

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

User = get_user_model()

TOP_MENU_ITEMS = [
    "Cargo",
    "Clearance",
    "Single Window",
    "Agent Management",
    "e-Docs",
    "Post Clearance Audit",
    "AEO",
    "More Information",
    "DW Service",
]

# route -> (own sections that must be present, other-area sections that
# must be absent)
AREA_PAGES = [
    ("cargo-direct-delivery", ["Sea Import", "Customs Area", "Direct Delivery"], ["Declaration Report", "Previous Data"]),
    ("cargo-service-request", ["Sea Import"], ["Petroleum Management", "Create UCR"]),
    ("clearance-workspace", ["Declaration", "Petroleum Management", "Create BOE Declaration"], ["Sea Import", "Previous Data"]),
    ("search-boe-declaration", ["Declaration"], ["Sea Import", "Create UCR"]),
    ("single-window-overview", ["Registration", "Previous Data", "Create UCR"], ["Sea Import", "Petroleum Management"]),
    ("single-window-create-ucr", ["Registration"], ["Sea Import", "Petroleum Management"]),
    ("single-window-search-ucr", ["Registration"], ["Sea Import", "Declaration Report"]),
]


def _author_client(client):
    staff = User.objects.create_user(username="nav-uniform-staff", email="nav@example.test", password="x", is_staff=True)
    client.force_login(staff)
    return client


def _top_bar(body):
    """The bar at the top of every simulator page: logo, service areas,
    notice chip, then the sign-in / sign-out control."""
    start = body.index('<header class="sim-top">')
    return body[start : body.index("</header>", start)]


def _service_menu(body):
    start = body.index('<nav class="sim-menu"')
    return body[start : body.index("</nav>", start)]


def _sidebar(body):
    start = body.index('id="sim-nav"')
    return body[start : body.index("</aside>", start)]


@pytest.mark.django_db
@pytest.mark.parametrize("route,own,absent", AREA_PAGES)
def test_top_menu_and_area_sidebar(client, route, own, absent):
    _author_client(client)
    response = client.get(reverse(route))
    assert response.status_code == 200
    body = response.content.decode()
    menu = _service_menu(body)
    for item in TOP_MENU_ITEMS:
        assert f">{item}<" in menu, f"top-menu item {item!r} missing on {route}"
    sidebar = _sidebar(body)
    for section in own:
        assert section in sidebar, f"own section {section!r} missing on {route}"
    for section in absent:
        assert section not in body, f"other-area section {section!r} leaked onto {route}"
    # The way back to the learning app is always in the sidebar.
    assert "Back to learning" in sidebar
    assert f'href="{reverse("dashboard")}"' in sidebar


@pytest.mark.django_db
def test_the_service_menu_lives_inside_the_top_bar(client):
    _author_client(client)
    body = client.get(reverse("simulator-portal")).content.decode()
    bar = _top_bar(body)
    assert bar.index('class="sim-logo"') < bar.index('class="sim-menu"')
    for item in TOP_MENU_ITEMS:
        assert f">{item}<" in bar, f"{item!r} left the bar"
    # One bar, not two: the menu appears nowhere else on the page.
    assert body.count('class="sim-menu"') == 1


@pytest.mark.django_db
def test_the_portal_sign_in_card_lives_in_the_sidebar(client, db):
    """Signed out of the simulator, the sidebar leads with the Login card."""
    body = client.get(reverse("simulator-portal")).content.decode()
    assert "data-open-simulator-login" in _sidebar(body)
    assert "data-open-simulator-login" not in _top_bar(body)


@pytest.mark.django_db
def test_a_signed_in_portal_offers_sign_out_from_the_top_bar(client):
    _author_client(client)
    body = client.get(reverse("simulator-portal")).content.decode()
    assert "data-open-review-dialog" in _top_bar(body)


@pytest.mark.django_db
def test_the_portal_leads_with_the_cargo_tracking_banner(client):
    """The workspace home is headed by its Cargo Tracking banner, not a page bar."""
    _author_client(client)
    body = client.get(reverse("simulator-portal")).content.decode()
    main = body[body.index('id="main-content"') :]
    assert '<h1 id="ct-h">Cargo Tracking</h1>' in main
    assert 'class="page-bar"' not in body
    assert body.count("<h1") == 1


@pytest.mark.django_db
def test_a_page_with_a_registered_head_shows_its_breadcrumb(client):
    _author_client(client)
    body = client.get(reverse("cargo-direct-delivery")).content.decode()
    page_bar = body[body.index('class="page-bar"') : body.index('id="main-content"')]
    assert "Direct Delivery" in page_bar
    assert 'class="crumbs"' in page_bar


@pytest.mark.django_db
def test_a_visitor_sees_the_sign_in_sidebar(client):
    """A visitor gets the simulator sidebar with the Login card, but no account
    identity, no way back to a learning account, and none of the admin chrome."""
    body = client.get(reverse("simulator-portal")).content.decode()
    sidebar = _sidebar(body)
    assert "data-open-simulator-login" in sidebar
    assert 'class="sim-account"' not in sidebar
    assert "Back to learning" not in sidebar
    assert 'id="nav-sidebar"' not in body
    assert "permission to view or edit anything" not in body
    assert '<header class="sim-top">' in body


@pytest.mark.django_db
def test_the_workspace_home_carries_no_area_menu(client):
    """The home is a launcher: its areas are entered from the top bar, so
    the Cargo tree belongs to the Cargo pages and not here."""
    _author_client(client)
    body = client.get(reverse("simulator-portal")).content.decode()
    for section in ("Sea Import", "Petroleum Management", "Create BOE Declaration", "Declaration Report", "Previous Data"):
        assert section not in body, f"area section {section!r} left the Cargo pages"
    # The home carries the prototype's home menus instead.
    sidebar = _sidebar(body)
    assert "Guide Navigation" in sidebar
    assert "Smuggling Report" in sidebar
    assert "Back to learning" in sidebar


@pytest.mark.django_db
@pytest.mark.parametrize("username,is_staff", (("home-learner", False), ("home-author", True)))
def test_the_area_bar_is_offered_only_with_simulator_access(client, username, is_staff):
    """Every service area is gated behind simulator access, so a learner who
    has not signed in to the playground is not shown a row of bounces."""
    user = User.objects.create_user(username=username, email=f"{username}@example.test", password="x", is_staff=is_staff)
    client.force_login(user)
    menu = _service_menu(client.get(reverse("simulator-portal")).content.decode())
    assert (">Cargo<" in menu) is is_staff
    assert 'href="/practical/more-information/"' in menu


@pytest.mark.django_db
def test_the_home_panel_leads_with_the_way_in_until_access_is_granted(client):
    """Login, Forgot Password? and Request Account sit in the sidebar as
    direct links, so nobody has to open the dialog to find them."""
    learner = User.objects.create_user(username="nav-learner", email="nl@example.test", password="x")
    client.force_login(learner)
    body = client.get(reverse("simulator-portal")).content.decode()
    assert "/practical/portal/?login=1" in body
    assert "/practical/portal/?login=1&amp;reset=1" in body
    assert reverse("register") in body
    panel = _sidebar(body)
    for label in ("Login", "Forgot Password?", "Request Account"):
        assert label in panel, f"{label!r} never reached the panel"

    _author_client(client)
    author_body = client.get(reverse("simulator-portal")).content.decode()
    assert "Forgot Password?" not in _sidebar(author_body)


@pytest.mark.django_db
def test_the_more_information_page_answers_a_visitor(client, db):
    """The explainer is in the top bar, and it has to be readable before
    anyone can sign in."""
    from onboarding.models import DisclaimerVersion

    DisclaimerVersion.objects.create(version=99, title="Not the real ICUMS", body="This is a training simulator.\nNothing here touches Customs.", is_current=True)
    response = client.get(reverse("simulator-more-information"))
    assert response.status_code == 200
    body = response.content.decode()
    assert "Not the real ICUMS" in body
    assert "This is a training simulator." in body
    assert ">Cargo<" not in _service_menu(body)
    assert reverse("register") in body


@pytest.mark.django_db
def test_the_sidebar_returns_for_a_signed_in_user(client):
    _author_client(client)
    body = client.get(reverse("simulator-portal")).content.decode()
    assert 'id="sim-nav"' in body


@pytest.mark.django_db
def test_top_menu_active_state_follows_the_area(client):
    _author_client(client)
    for route, area in (
        ("cargo-direct-delivery", "Cargo"),
        ("clearance-workspace", "Clearance"),
        ("single-window-create-ucr", "Single Window"),
    ):
        menu = _service_menu(client.get(reverse(route)).content.decode())
        currents = re.findall(r'aria-current="page"[^>]*>([^<]+)</a>', menu)
        assert currents == [area], f"{route}: active top-menu items were {currents}"


@pytest.mark.django_db
def test_every_sidebar_destination_resolves(client):
    client = _author_client(client)
    hrefs = set()
    for route in ("simulator-portal", "clearance-workspace", "single-window-overview"):
        body = client.get(reverse(route)).content.decode()
        hrefs.update(re.findall(r'href="(/practical/[^"#]+)"', body))
    assert len(hrefs) > 60  # the three trees carry the full simulator map
    for href in sorted(hrefs):
        response = client.get(href)
        assert response.status_code == 200, f"{href} returned {response.status_code}"


@pytest.mark.django_db
def test_guided_practical_pages_keep_the_learning_navigation(client):
    """The guided scenario pages are learning surfaces: they keep the
    student navigation, not the simulator menus."""
    staff = User.objects.create_user(username="nav-guided-staff", email="ng@example.test", password="x", is_staff=True)
    client.force_login(staff)
    response = client.get(reverse("scenario-list"))
    assert response.status_code in (200, 302)
    if response.status_code == 200:
        assert b"Create BOE Declaration" not in response.content
        assert b"Theory" in response.content
