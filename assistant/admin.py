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
from unfold.decorators import action
from unfold.widgets import UnfoldAdminSelectWidget, UnfoldAdminTextInputWidget

from core.admin_pagination import ModelAdmin

from .models import KEY_NAME_RULE, AssistantGuide, AssistantGuideRevision, AssistantMessage, AssistantSettings, key_name_allowed
from .providers import ProviderError, connector_for


class AssistantSettingsForm(forms.ModelForm):
    """Model is a dropdown of the service's models once the list has been refreshed
    (2026-12-16); a name the list lacks can still be typed in the box under it."""

    other_model = forms.CharField(
        label="Or type a model name",
        required=False,
        max_length=200,
        widget=UnfoldAdminTextInputWidget,
        help_text="Only if the model you want isn't in the list.",
    )

    class Meta:
        model = AssistantSettings
        fields = ("enabled", "api_style", "base_url", "api_key_env", "model", "max_answer_tokens")

    def clean_api_key_env(self):
        name = (self.cleaned_data.get("api_key_env") or "").strip()
        if not key_name_allowed(name):
            raise forms.ValidationError(KEY_NAME_RULE)
        return name

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        names = list(self.instance.available_models or [])
        if not names:
            return
        free = set(self.instance.free_models or []) & set(names)
        if free:
            # OpenRouter: free models first, in their own group (2026-12-16).
            choices = [
                ("", "Choose a model"),
                ("Free", [(name, name) for name in names if name in free]),
                ("Paid", [(name, name) for name in names if name not in free]),
            ]
        else:
            choices = [("", "Choose a model")] + [(name, name) for name in names]
        current = (self.instance.model or "").strip()
        if current and current not in names:
            choices.append((current, f"{current} (not in the service's list)"))
        self.fields["model"] = forms.ChoiceField(
            label="Model",
            choices=choices,
            required=False,
            widget=UnfoldAdminSelectWidget,
            help_text="Use Refresh model list to update the choices.",
        )

    def clean(self):
        cleaned = super().clean()
        typed = (cleaned.get("other_model") or "").strip()
        if typed:
            cleaned["model"] = typed
            self.instance.model = typed
        return cleaned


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

    def get_fieldsets(self, request, obj=None):
        """The typed-name box only shows beside the dropdown, once there is a list."""
        if obj is not None and obj.available_models:
            return (
                self.fieldsets[0], self.fieldsets[1],
                ("Model", {"fields": ("model", "other_model", "models_list", "max_answer_tokens")}),
                self.fieldsets[3],
            )
        return self.fieldsets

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
        if not obj.key_name_allowed():
            return KEY_NAME_RULE
        if obj.api_key():
            return f"Found in {obj.api_key_env} (hidden)."
        return f"{obj.api_key_env} is not set on this server. Add it to the .env file and restart."

    @admin.display(description="Models from the service")
    def models_list(self, obj):
        if not obj.available_models:
            return "None yet. Save the connection, then use Refresh model list."
        when = timezone.localtime(obj.models_refreshed_at).strftime("%d %b %Y %H:%M") if obj.models_refreshed_at else ""
        free = len(obj.free_models or [])
        counted = f"{len(obj.available_models)} models ({free} free)" if free else f"{len(obj.available_models)} models"
        return f"{counted}, refreshed {when}. Choose one in Model."

    def save_model(self, request, obj, form, change):
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)

    def _back(self, object_id):
        return HttpResponseRedirect(reverse("admin:assistant_assistantsettings_change", args=[object_id]))

    @action(description="Refresh model list", url_path="refresh-models", icon="refresh", permissions=["change"])
    def refresh_models(self, request, object_id):
        cfg = AssistantSettings.objects.get(pk=object_id)
        try:
            connector = connector_for(cfg)
            names = connector.list_models(cfg)
        except ProviderError as exc:
            messages.error(request, f"Could not get the model list: {exc}")
            return self._back(object_id)
        cfg.available_models = names
        free = list(getattr(connector, "free", []) or [])
        cfg.free_models = free
        cfg.models_refreshed_at = timezone.now()
        cfg.save(update_fields=["available_models", "free_models", "models_refreshed_at", "updated_at"])
        if names and free:
            messages.success(request, f"Found {len(names)} models, {len(free)} of them free.")
        elif names:
            messages.success(request, f"Found {len(names)} models.")
        else:
            messages.warning(request, "The service listed no models. Type the model name instead.")
        return self._back(object_id)

    @action(description="Test connection", url_path="test-connection", icon="network_check", permissions=["change"])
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


@admin.register(AssistantGuide)
class AssistantGuideAdmin(ModelAdmin):
    """The help assistant's guide, edited here (2026-12-16). Saving keeps the replaced text."""

    fields = ("text", "updated_at", "updated_by")
    readonly_fields = ("updated_at", "updated_by")

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        field = super().formfield_for_dbfield(db_field, request, **kwargs)
        if db_field.name == "text":
            field.widget.attrs["rows"] = 40
        return field

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        obj = AssistantGuide.load()
        return HttpResponseRedirect(reverse("admin:assistant_assistantguide_change", args=[obj.pk]))

    def save_model(self, request, obj, form, change):
        if change and "text" in form.changed_data:
            before = AssistantGuide.objects.filter(pk=obj.pk).values_list("text", flat=True).first() or ""
            AssistantGuideRevision.objects.create(text=before, replaced_by=request.user)
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(AssistantGuideRevision)
class AssistantGuideRevisionAdmin(ModelAdmin):
    """Read only: the guide as it was before each save."""

    list_display = ("replaced_at", "replaced_by", "length")
    fields = ("replaced_at", "replaced_by", "text")
    readonly_fields = fields

    @admin.display(description="Length")
    def length(self, obj):
        return f"{len(obj.text):,} characters"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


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
