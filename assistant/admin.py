"""Advanced Admin pages for the help assistant (2026-12-16):

- Help assistant settings: one page to switch it on, pick the API style,
  address, key variable and model, refresh the model list and test the
  connection.
- Help assistant questions: every question and answer, read only.
"""
from django import forms
from django.contrib import admin, messages
from django.http import HttpResponseRedirect
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from unfold.decorators import action
from unfold.widgets import UnfoldAdminTextInputWidget

from core.admin_pagination import ModelAdmin

from .models import AssistantMessage, AssistantSettings
from .providers import ProviderError, connector_for


class ModelNameWidget(UnfoldAdminTextInputWidget):
    """A text box with the service's model names as suggestions, so a model
    can be picked from the list or typed in."""

    def __init__(self, choices=(), attrs=None):
        self.choices = list(choices)
        super().__init__(attrs={"list": "assistant-models", "autocomplete": "off", **(attrs or {})})

    def render(self, name, value, attrs=None, renderer=None):
        box = super().render(name, value, attrs, renderer)
        options = format_html_join("", '<option value="{}">', ((choice,) for choice in self.choices))
        return format_html('{}<datalist id="assistant-models">{}</datalist>', box, options)


class AssistantSettingsForm(forms.ModelForm):
    class Meta:
        model = AssistantSettings
        fields = ("enabled", "api_style", "base_url", "api_key_env", "model", "max_answer_tokens")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["model"].widget = ModelNameWidget(choices=self.instance.available_models or [])


@admin.register(AssistantSettings)
class AssistantSettingsAdmin(ModelAdmin):
    form = AssistantSettingsForm
    fieldsets = (
        (None, {"fields": ("enabled",)}),
        ("Connection", {"fields": ("api_style", "base_url", "api_key_env", "key_status")}),
        ("Model", {"fields": ("model", "models_list", "max_answer_tokens")}),
        ("Last change", {"fields": ("updated_at", "updated_by")}),
    )
    readonly_fields = ("key_status", "models_list", "updated_at", "updated_by")
    actions_detail = ("refresh_models", "test_connection")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        # One row: the list page opens the settings straight away.
        obj = AssistantSettings.load()
        return HttpResponseRedirect(reverse("admin:assistant_assistantsettings_change", args=[obj.pk]))

    @admin.display(description="API key")
    def key_status(self, obj):
        if not obj.api_key_env.strip():
            return "No variable named."
        if obj.api_key():
            return f"Found in {obj.api_key_env} (hidden)."
        return f"{obj.api_key_env} is not set on this server. Add it to the .env file and restart."

    @admin.display(description="Models from the service")
    def models_list(self, obj):
        if not obj.available_models:
            return "None yet. Save the connection, then use Refresh model list."
        when = timezone.localtime(obj.models_refreshed_at).strftime("%d %b %Y %H:%M") if obj.models_refreshed_at else ""
        return f"{len(obj.available_models)} models, refreshed {when}. Start typing in Model to pick one."

    def save_model(self, request, obj, form, change):
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)

    def _back(self, object_id):
        return HttpResponseRedirect(reverse("admin:assistant_assistantsettings_change", args=[object_id]))

    @action(description="Refresh model list", url_path="refresh-models", icon="refresh")
    def refresh_models(self, request, object_id):
        cfg = AssistantSettings.objects.get(pk=object_id)
        try:
            names = connector_for(cfg).list_models(cfg)
        except ProviderError as exc:
            messages.error(request, f"Could not get the model list: {exc}")
            return self._back(object_id)
        cfg.available_models = names
        cfg.models_refreshed_at = timezone.now()
        cfg.save(update_fields=["available_models", "models_refreshed_at", "updated_at"])
        if names:
            messages.success(request, f"Found {len(names)} models.")
        else:
            messages.warning(request, "The service listed no models. Type the model name instead.")
        return self._back(object_id)

    @action(description="Test connection", url_path="test-connection", icon="network_check")
    def test_connection(self, request, object_id):
        cfg = AssistantSettings.objects.get(pk=object_id)
        missing = [p for p in (cfg.problem(),) if p and p != "The help assistant is switched off."]
        if missing:
            messages.error(request, f"Not ready: {missing[0]}")
            return self._back(object_id)
        connector = connector_for(cfg)
        try:
            reply = "".join(connector.stream(cfg, "Reply with the single word: ready", [{"role": "user", "content": "Are you there?"}]))
        except ProviderError as exc:
            messages.error(request, f"Test failed: {exc}")
            return self._back(object_id)
        messages.success(request, f"Connected. {cfg.model} replied: {reply.strip()[:120] or '(empty reply)'}")
        return self._back(object_id)


@admin.register(AssistantMessage)
class AssistantMessageAdmin(ModelAdmin):
    list_display = ("created_at", "user", "role", "short_question", "source_label", "in_assessment", "status", "model")
    list_filter = ("role", "in_assessment", "status", "model", "created_at")
    search_fields = ("question", "answer", "page_title", "source_label", "user__username")
    date_hierarchy = "created_at"
    readonly_fields = [f.name for f in AssistantMessage._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description="Question")
    def short_question(self, obj):
        return obj.question[:90]
