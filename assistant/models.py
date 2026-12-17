"""Help assistant: the connection settings (one row) and the log of every
question and answer (2026-12-16).

The assistant works with any AI service. Advanced Admin picks the API style,
the service's address, the name of the environment variable that holds the
key, and the model. The key itself is never stored in the database."""
import os
import re
import uuid

from django.conf import settings
from django.db import models


#: The only environment variables the assistant may read a key from (2026-12-17).
KEY_NAME_PATTERN = re.compile(r"[A-Z][A-Z0-9_]*_API_KEY")
KEY_NAME_RULE = "The API key variable must be a name ending in _API_KEY, e.g. AI_MODEL_API_KEY."


def key_name_allowed(name) -> bool:
    return bool(KEY_NAME_PATTERN.fullmatch((name or "").strip()))


class AssistantSettings(models.Model):
    """How the help assistant reaches its AI service. One row."""

    SINGLETON = 1

    class ApiStyle(models.TextChoices):
        OPENAI = "openai", "OpenAI-compatible"
        ANTHROPIC = "anthropic", "Anthropic"
        OPENROUTER = "openrouter", "OpenRouter"

    enabled = models.BooleanField(
        default=False,
        help_text="Turn the help assistant on or off for everyone.",
    )
    api_style = models.CharField(
        "API style",
        max_length=12,
        choices=ApiStyle.choices,
        default=ApiStyle.OPENAI,
        help_text=(
            "OpenAI-compatible covers most services and gateways (OpenAI, DeepSeek, Qwen, GLM, Kimi, "
            "Ollama and similar). Anthropic is for an Anthropic key used directly. OpenRouter is for an "
            "OpenRouter key."
        ),
    )
    base_url = models.CharField(
        "Base URL",
        max_length=300,
        blank=True,
        help_text=(
            "The service's address, e.g. https://api.openai.com/v1 for OpenAI-compatible services. "
            "Leave blank for Anthropic's or OpenRouter's own address."
        ),
    )
    api_key_env = models.CharField(
        "API key variable",
        max_length=100,
        default="AI_MODEL_API_KEY",
        help_text="Name of the environment variable (in the server's .env) that holds the key. The key itself is never stored here.",
    )
    model = models.CharField(
        max_length=200,
        blank=True,
        help_text="Pick from the service's list (use Refresh model list), or type a model name.",
    )
    max_answer_tokens = models.PositiveIntegerField(
        default=1500,
        help_text="Upper limit on the length of one answer.",
    )
    available_models = models.JSONField(default=list, blank=True, editable=False)
    # The models among them the service lists at no cost (OpenRouter only, 2026-12-16).
    free_models = models.JSONField(default=list, blank=True, editable=False)
    models_refreshed_at = models.DateTimeField(null=True, blank=True, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False,
    )

    class Meta:
        verbose_name = verbose_name_plural = "help assistant settings"

    def __str__(self) -> str:
        return "Help assistant settings"

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=cls.SINGLETON)[0]

    def key_name_allowed(self) -> bool:
        return key_name_allowed(self.api_key_env)

    def api_key(self) -> str:
        # Only a variable named *_API_KEY is ever read, so the settings can
        # never be used to send another server secret (DJANGO_SECRET_KEY,
        # POSTGRES_PASSWORD …) to the base URL (2026-12-17).
        if not self.key_name_allowed():
            return ""
        return os.environ.get(self.api_key_env.strip(), "").strip()

    def problem(self) -> str:
        """Why the assistant cannot answer yet, or "" when it can."""
        if not self.enabled:
            return "The help assistant is switched off."
        if not self.model.strip():
            return "No model has been chosen."
        if self.api_style == self.ApiStyle.OPENAI and not self.base_url.strip():
            return "No base URL has been set."
        if not self.key_name_allowed():
            return KEY_NAME_RULE
        if not self.api_key():
            return f"The environment variable {self.api_key_env or '(none)'} is not set."
        return ""


class AssistantGuide(models.Model):
    """The guide the help assistant answers from, edited in Advanced Admin (2026-12-16).

    One row. The whole text is sent with every question, except notes in
    <!-- comments -->, which are for whoever edits it. It started as
    assistant/knowledge/app_guide.md; every save keeps the text it replaced in
    AssistantGuideRevision."""

    SINGLETON = 1

    text = models.TextField(
        "Guide",
        blank=True,
        help_text=(
            "Everything the help assistant knows about the app, sent with every question. "
            "Notes in &lt;!-- comments --&gt; are not sent. Keep personal details out."
        ),
    )
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False,
    )

    class Meta:
        verbose_name = verbose_name_plural = "help assistant guide"

    def __str__(self) -> str:
        return "Help assistant guide"

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=cls.SINGLETON)[0]


class AssistantGuideRevision(models.Model):
    """The guide as it was before one save: who replaced it and when."""

    text = models.TextField()
    replaced_at = models.DateTimeField(auto_now_add=True, db_index=True)
    replaced_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        ordering = ("-replaced_at", "-id")
        verbose_name = "earlier guide"
        verbose_name_plural = "earlier guides"

    def __str__(self) -> str:
        return f"Guide replaced {self.replaced_at:%d %b %Y %H:%M}"


class AssistantMessage(models.Model):
    """One question and its answer. Kept so staff can see where people get
    stuck. Holds no names or emails beyond the link to the user."""

    class Status(models.TextChoices):
        ANSWERED = "answered", "Answered"
        FAILED = "failed", "Failed"
        STOPPED = "stopped", "Stopped early"

    conversation = models.UUIDField(default=uuid.uuid4, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="assistant_messages")
    role = models.CharField(max_length=20)
    page_path = models.CharField(max_length=300, blank=True)
    page_title = models.CharField(max_length=300, blank=True)
    source_label = models.CharField("answered from", max_length=300, blank=True)
    in_assessment = models.BooleanField(default=False)
    question = models.TextField()
    answer = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ANSWERED)
    error = models.TextField(blank=True)
    api_style = models.CharField(max_length=12, blank=True)
    model = models.CharField(max_length=200, blank=True)
    input_tokens = models.PositiveIntegerField(null=True, blank=True)
    output_tokens = models.PositiveIntegerField(null=True, blank=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("-created_at",)
        verbose_name = "help assistant question"
        verbose_name_plural = "help assistant questions"

    def __str__(self) -> str:
        return self.question[:80]
