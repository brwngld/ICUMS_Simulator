"""{% help_assistant %}: the help assistant's chat button and panel.

Shown on every signed-in page outside /admin/ while the assistant is switched
on in Advanced Admin (Help assistant settings)."""
from django import template
from django.middleware.csrf import get_token

from assistant import knowledge
from assistant.models import AssistantSettings

register = template.Library()


@register.inclusion_tag("assistant/widget.html", takes_context=True)
def help_assistant(context):
    request = context.get("request")
    user = getattr(request, "user", None)
    if not request or not user or not user.is_authenticated or request.path.startswith("/admin/"):
        return {"show": False}
    if not AssistantSettings.load().enabled:
        return {"show": False}
    return {
        "show": True,
        "csrf": get_token(request),
        "assessment": knowledge.in_assessment(user, request.path),
    }
