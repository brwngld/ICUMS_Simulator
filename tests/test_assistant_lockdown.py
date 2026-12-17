"""The help assistant's settings can't be used to leak server secrets (2026-12-17)."""

from unittest import mock

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied
from django.test import RequestFactory

from assistant.admin import AssistantSettingsForm
from assistant.models import KEY_NAME_RULE, AssistantSettings


@pytest.mark.parametrize("name", ["DJANGO_SECRET_KEY", "POSTGRES_PASSWORD", "PATH", "ai_model_api_key", "API_KEY", "X_API_KEY_2"])
@pytest.mark.django_db
def test_a_non_api_key_variable_is_never_read(monkeypatch, name):
    monkeypatch.setenv(name, "server-secret")
    cfg = AssistantSettings.load()
    cfg.api_key_env = name
    assert cfg.api_key() == ""
    cfg.enabled, cfg.model, cfg.base_url = True, "m", "https://example.invalid/v1"
    assert cfg.problem() == KEY_NAME_RULE


@pytest.mark.django_db
def test_an_api_key_variable_is_read(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    cfg = AssistantSettings.load()
    cfg.api_key_env = "OPENROUTER_API_KEY"
    assert cfg.api_key() == "sk-test"


@pytest.mark.django_db
def test_the_form_refuses_another_variable_name():
    cfg = AssistantSettings.load()
    data = {"enabled": "", "api_style": cfg.api_style, "base_url": "https://example.invalid/v1",
            "model": "", "other_model": "", "max_answer_tokens": "1500"}
    refused = AssistantSettingsForm(data={**data, "api_key_env": "DJANGO_SECRET_KEY"}, instance=cfg)
    assert not refused.is_valid() and refused.errors["api_key_env"] == [KEY_NAME_RULE]
    assert AssistantSettingsForm(data={**data, "api_key_env": " AI_MODEL_API_KEY "}, instance=cfg).is_valid()


@pytest.mark.parametrize("action", ["refresh_models", "test_connection"])
@pytest.mark.django_db
def test_view_only_staff_cannot_run_the_actions(action):
    user = get_user_model().objects.create_user("viewer", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="view_assistantsettings"))
    cfg = AssistantSettings.load()
    request = RequestFactory().get("/")
    request.user = get_user_model().objects.get(pk=user.pk)
    model_admin = admin.site._registry[AssistantSettings]
    with mock.patch("assistant.admin.connector_for") as connector, pytest.raises(PermissionDenied):
        getattr(model_admin, action)(request, cfg.pk)
    connector.assert_not_called()
