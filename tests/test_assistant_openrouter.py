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
