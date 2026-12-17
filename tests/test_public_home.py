"""The public homepage and the files search engines read (2026-12-17)."""

import json
import re

import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse

ORIGIN = "https://www.example-training.test"


@pytest.mark.django_db
@override_settings(SITE_ORIGIN=ORIGIN)
def test_signed_out_visitors_get_the_homepage_with_seo_tags(client):
    response = client.get("/")
    html = response.content.decode()
    assert response.status_code == 200 and "data-public-home" in html
    assert f'<link rel="canonical" href="{ORIGIN}/">' in html
    assert '<meta name="description"' in html and 'property="og:title"' in html
    assert html.count("<h1") == 1
    assert reverse("register") in html and reverse("login") in html
    # Never presented as the official system.
    assert "not affiliated with" in html
    data = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1))
    assert {node["@type"] for node in data["@graph"]} == {"WebSite", "EducationalOrganization", "FAQPage"}


@pytest.mark.django_db
def test_signed_in_users_still_get_their_dashboard(client):
    user = get_user_model().objects.create_user("home-learner", password="x")
    client.force_login(user)
    response = client.get("/")
    assert "data-public-home" not in response.content.decode()


@override_settings(SITE_ORIGIN=ORIGIN)
def test_robots_allows_the_public_pages_only_and_names_the_sitemap(client):
    text = client.get("/robots.txt").content.decode()
    assert "Allow: /$" in text and "Allow: /accounts/register/" in text and "Disallow: /" in text
    assert f"Sitemap: {ORIGIN}/sitemap.xml" in text


@override_settings(SITE_ORIGIN=ORIGIN)
def test_sitemap_lists_the_homepage_register_and_sign_in(client):
    response = client.get("/sitemap.xml")
    assert response["Content-Type"] == "application/xml"
    locs = re.findall(r"<loc>(.*?)</loc>", response.content.decode())
    assert locs == [f"{ORIGIN}/", f"{ORIGIN}{reverse('register')}", f"{ORIGIN}{reverse('login')}"]
