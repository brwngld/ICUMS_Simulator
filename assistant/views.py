"""The help assistant's one endpoint: a question in, the answer streamed out.

The answer comes back as newline-delimited JSON so the page can show it as it
is written:

    {"type": "text", "text": "..."}          a piece of the answer
    {"type": "done", "source": "...", "href": "..."}   finished
    {"type": "error"}                         the service could not answer

Every question is saved with its answer (or the reason it failed).
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import timedelta

from django.http import JsonResponse, StreamingHttpResponse
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import knowledge
from .models import AssistantMessage, AssistantSettings
from .providers import ProviderError, connector_for

logger = logging.getLogger(__name__)

MAX_QUESTION_CHARS = 2000
HISTORY_TURNS = 6
PER_MINUTE_LIMIT = 8


def _event(**data) -> bytes:
    return (json.dumps(data) + "\n").encode("utf-8")


def _body(request) -> dict:
    try:
        data = json.loads(request.body or b"{}")
    except (ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


@require_POST
def ask(request):
    # A signed-out browser gets 401, not the sign-in page, so the chat can say
    # it was signed out rather than blame the connection.
    if not request.user.is_authenticated:
        return JsonResponse({"error": "signed out"}, status=401)
    data = _body(request)
    question = str(data.get("question") or "").strip()
    if not question or len(question) > MAX_QUESTION_CHARS:
        return JsonResponse({"error": "invalid question"}, status=400)
    try:
        conversation = uuid.UUID(str(data.get("conversation")))
    except ValueError:
        conversation = uuid.uuid4()
    page_path = str(data.get("page_path") or "")[:300]
    page_title = str(data.get("page_title") or "")[:300]

    cfg = AssistantSettings.load()
    if not cfg.enabled:
        return JsonResponse({"error": "switched off"}, status=503)

    user = request.user
    recent = AssistantMessage.objects.filter(user=user, created_at__gt=timezone.now() - timedelta(minutes=1)).count()
    role = knowledge.role_for(user)
    assessment = knowledge.in_assessment(user, page_path)
    page_label, page_text = knowledge.page_context(user, page_path, page_title)
    record = AssistantMessage(
        conversation=conversation, user=user, role=role, page_path=page_path, page_title=page_title,
        source_label=page_label, in_assessment=assessment, question=question,
        api_style=cfg.api_style, model=cfg.model.strip(),
    )

    problem = cfg.problem() or ("Too many questions in a minute." if recent >= PER_MINUTE_LIMIT else "")
    if problem:
        record.status = AssistantMessage.Status.FAILED
        record.error = problem
        record.save()
        return StreamingHttpResponse(iter([_event(type="error")]), content_type="application/x-ndjson")

    history = []
    earlier = AssistantMessage.objects.filter(
        user=user, conversation=conversation, status=AssistantMessage.Status.ANSWERED,
    ).order_by("-created_at")[:HISTORY_TURNS]
    for turn in reversed(list(earlier)):
        history += [{"role": "user", "content": turn.question}, {"role": "assistant", "content": turn.answer}]
    messages = history + [{"role": "user", "content": question}]
    system = knowledge.system_prompt(role, assessment, page_label, page_path, page_text)
    connector = connector_for(cfg)

    def stream():
        started = time.monotonic()
        pieces = []
        record.status = AssistantMessage.Status.STOPPED
        try:
            for text in connector.stream(cfg, system, messages):
                pieces.append(text)
                yield _event(type="text", text=text)
            record.status = AssistantMessage.Status.ANSWERED
            yield _event(type="done", source=page_label, href=page_path if page_label else "")
        except ProviderError as exc:
            record.status = AssistantMessage.Status.FAILED
            record.error = str(exc)
            yield _event(type="error")
        except Exception as exc:  # never leave the learner with a broken stream
            logger.exception("Help assistant failed")
            record.status = AssistantMessage.Status.FAILED
            record.error = f"{type(exc).__name__}: {exc}"[:500]
            yield _event(type="error")
        finally:
            record.answer = "".join(pieces)
            record.input_tokens, record.output_tokens = connector.usage
            record.duration_ms = int((time.monotonic() - started) * 1000)
            record.save()

    response = StreamingHttpResponse(stream(), content_type="application/x-ndjson")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response
