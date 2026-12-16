"""OpenRouter as a third API style (2026-12-16): OpenAI-compatible client at OpenRouter's address."""
import pytest

from assistant.models import AssistantSettings
from assistant.providers import OpenRouter, connector_for


@pytest.mark.django_db
def test_openrouter_uses_its_own_address_and_names_the_app(monkeypatch):
    monkeypatch.setenv("AI_MODEL_API_KEY", "test-key")
    cfg = AssistantSettings.load()
    cfg.api_style, cfg.base_url, cfg.model = AssistantSettings.ApiStyle.OPENROUTER, "", "vendor/some-model"
    cfg.enabled = True
    connector = connector_for(cfg)
    assert isinstance(connector, OpenRouter)
    client = connector._client(cfg)
    assert str(client.base_url).rstrip("/") == "https://openrouter.ai/api/v1"
    assert client.default_headers["X-OpenRouter-Title"] == "Customs Training Simulator"
    assert "HTTP-Referer" not in client.default_headers
    assert cfg.problem() == ""  # no Base URL needed

    cfg.base_url = "https://proxy.example.test/v1"
    assert str(connector._client(cfg).base_url).rstrip("/") == "https://proxy.example.test/v1"


def test_free_means_every_price_is_zero():
    from assistant.providers import is_free

    assert is_free({"prompt": "0", "completion": "0"})
    assert is_free({"prompt": "0", "completion": "0", "request": "0", "image": "0.0"})
    assert not is_free({"prompt": "0", "completion": "0", "request": "0.1"})  # charged per request
    assert not is_free({"prompt": "-1", "completion": "-1"})  # variable-price router
    assert not is_free({"prompt": "0", "completion": "0", "overrides": [{"prompt": "0.00001"}]})
    assert not is_free({}) and not is_free(None)


@pytest.mark.django_db
def test_refresh_keeps_the_free_list_and_the_dropdown_groups_it(client, monkeypatch):
    from types import SimpleNamespace

    from django.urls import reverse

    from accounts.models import User

    listed = [
        SimpleNamespace(id="vendor/paid-model", pricing={"prompt": "0.000001", "completion": "0.000002"}),
        SimpleNamespace(id="vendor/free-model:free", pricing={"prompt": "0", "completion": "0"}),
        SimpleNamespace(id="vendor/per-request", pricing={"prompt": "0", "completion": "0", "request": "0.1"}),
    ]
    monkeypatch.setattr(OpenRouter, "_client", lambda self, cfg: SimpleNamespace(models=SimpleNamespace(list=lambda: listed)))
    cfg = AssistantSettings.load()
    cfg.api_style = AssistantSettings.ApiStyle.OPENROUTER
    cfg.save()
    client.force_login(User.objects.create_superuser(username="free-admin", email="free-admin@example.test", password="x"))
    page = client.get(reverse("admin:assistant_assistantsettings_refresh_models", args=[cfg.pk]), follow=True).content.decode()
    assert "Found 3 models, 1 of them free." in page
    cfg.refresh_from_db()
    assert cfg.free_models == ["vendor/free-model:free"]
    assert "3 models (1 free)" in page
    free_group = page.index('<optgroup label="Free">')
    paid_group = page.index('<optgroup label="Paid">')
    assert free_group < page.index('value="vendor/free-model:free"') < paid_group < page.index('value="vendor/per-request"')
