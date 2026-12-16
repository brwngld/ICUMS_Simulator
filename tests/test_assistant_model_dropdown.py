"""Help assistant settings: Model is a dropdown of the service's models once the list is refreshed,
with a box to type a name the list lacks (2026-12-16)."""
import pytest
from django.urls import reverse

from accounts.models import User
from assistant.models import AssistantSettings

NAMES = ["model-alpha", "model-beta"]


@pytest.fixture
def page(client, db):
    admin_user = User.objects.create_superuser(username="dropdown-admin", email="dropdown-admin@example.test", password="x")
    client.force_login(admin_user)
    cfg = AssistantSettings.load()
    cfg.available_models = NAMES
    cfg.model = "model-gamma"
    cfg.save()
    return reverse("admin:assistant_assistantsettings_change", args=[cfg.pk]), cfg


def _post(client, url, cfg, **changes):
    data = {"enabled": "", "api_style": cfg.api_style, "base_url": "https://service.example.test/v1",
            "api_key_env": cfg.api_key_env, "model": "", "other_model": "", "max_answer_tokens": "1500", "_save": "Save"}
    data.update(changes)
    return client.post(url, data)


@pytest.mark.django_db
def test_model_is_a_dropdown_keeping_an_unlisted_current_name(client, page):
    url, _ = page
    html = client.get(url).content.decode()
    assert '<select name="model"' in html and "<datalist" not in html
    for name in NAMES:
        assert f'<option value="{name}"' in html
    assert "model-gamma (not in the service&#x27;s list)" in html
    assert 'name="other_model"' in html


@pytest.mark.django_db
def test_picking_and_typing_a_model(client, page):
    url, cfg = page
    assert _post(client, url, cfg, model="model-beta").status_code == 302
    assert AssistantSettings.load().model == "model-beta"
    assert _post(client, url, cfg, model="model-alpha", other_model=" typed-model ").status_code == 302
    assert AssistantSettings.load().model == "typed-model"


@pytest.mark.django_db
def test_without_a_list_model_stays_a_text_box(client, page):
    url, cfg = page
    AssistantSettings.objects.filter(pk=cfg.pk).update(available_models=[])
    html = client.get(url).content.decode()
    assert '<input type="text" name="model"' in html and 'name="other_model"' not in html
