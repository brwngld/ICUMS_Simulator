"""Connectors to AI services, one per API style, behind one interface.

Every connector offers:
- ``stream(cfg, system, messages)``: yields the answer's text piece by piece;
  afterwards ``.usage`` holds ``(input_tokens, output_tokens)`` when the
  service reported them.
- ``list_models(cfg)``: the model names the service offers.

``messages`` is ``[{"role": "user"|"assistant", "content": str}, ...]``.
Failures raise ``ProviderError`` with a short reason for the log; learners
only ever see the approved "couldn't answer" message.

To support another API style, add a connector class and list it in
``CONNECTORS``.
"""
from __future__ import annotations

TIMEOUT_SECONDS = 90


class ProviderError(Exception):
    """The service could not answer. ``str(error)`` is the reason for staff."""


def _reason(exc: Exception) -> str:
    name = type(exc).__name__
    status = getattr(exc, "status_code", None)
    if name == "AuthenticationError" or status == 401:
        return "The service rejected the API key."
    if name == "PermissionDeniedError" or status == 403:
        return "The key is not allowed to use this model."
    if name == "NotFoundError" or status == 404:
        return "The service does not know this model or address."
    if name == "RateLimitError" or status == 429:
        return "The service is busy (rate limit). Try again shortly."
    if name in ("APIConnectionError", "APITimeoutError"):
        return "Could not reach the service."
    message = getattr(exc, "message", "") or str(exc)
    return f"{name}: {message}"[:500]


class OpenAICompatible:
    label = "OpenAI-compatible"

    def __init__(self):
        self.usage = (None, None)
        # Filled by list_models where the service says which models cost nothing.
        self.free = []

    def _client(self, cfg):
        import openai

        return openai.OpenAI(api_key=cfg.api_key(), base_url=cfg.base_url.strip(), timeout=TIMEOUT_SECONDS, max_retries=1)

    def stream(self, cfg, system, messages):
        import openai

        client = self._client(cfg)
        payload = [{"role": "system", "content": system}, *messages]
        limit = {"max_tokens": cfg.max_answer_tokens}
        try:
            try:
                chunks = client.chat.completions.create(model=cfg.model.strip(), messages=payload, stream=True, **limit)
            except openai.BadRequestError as exc:
                # Newer OpenAI models take max_completion_tokens instead.
                if "max_tokens" not in str(exc):
                    raise
                limit = {"max_completion_tokens": cfg.max_answer_tokens}
                chunks = client.chat.completions.create(model=cfg.model.strip(), messages=payload, stream=True, **limit)
            for chunk in chunks:
                usage = getattr(chunk, "usage", None)
                if usage:
                    self.usage = (getattr(usage, "prompt_tokens", None), getattr(usage, "completion_tokens", None))
                for choice in chunk.choices or []:
                    text = getattr(choice.delta, "content", None)
                    if text:
                        yield text
        except openai.OpenAIError as exc:
            raise ProviderError(_reason(exc)) from exc

    def list_models(self, cfg):
        import openai

        try:
            return sorted({m.id for m in self._client(cfg).models.list()})
        except openai.OpenAIError as exc:
            raise ProviderError(_reason(exc)) from exc


class Anthropic:
    label = "Anthropic"

    def __init__(self):
        self.usage = (None, None)
        self.free = []

    def _client(self, cfg):
        import anthropic

        kwargs = {"api_key": cfg.api_key(), "timeout": TIMEOUT_SECONDS, "max_retries": 1}
        if cfg.base_url.strip():
            kwargs["base_url"] = cfg.base_url.strip()
        return anthropic.Anthropic(**kwargs)

    def stream(self, cfg, system, messages):
        import anthropic

        client = self._client(cfg)
        try:
            with client.messages.stream(
                model=cfg.model.strip(),
                max_tokens=cfg.max_answer_tokens,
                # The system text is the same for every question on a page,
                # so it is cached between questions.
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=messages,
            ) as stream:
                for text in stream.text_stream:
                    yield text
                final = stream.get_final_message()
            self.usage = (final.usage.input_tokens, final.usage.output_tokens)
            if final.stop_reason == "refusal":
                raise ProviderError("The model declined to answer (refusal).")
        except anthropic.AnthropicError as exc:
            raise ProviderError(_reason(exc)) from exc

    def list_models(self, cfg):
        import anthropic

        try:
            return sorted({m.id for m in self._client(cfg).models.list()})
        except anthropic.AnthropicError as exc:
            raise ProviderError(_reason(exc)) from exc


class OpenRouter(OpenAICompatible):
    """OpenRouter (2026-12-16): its OpenAI-compatible Chat Completions API, at its own
    address unless Base URL says otherwise. The app names itself with OpenRouter's
    optional X-OpenRouter-Title header; no site address is sent."""

    label = "OpenRouter"
    BASE_URL = "https://openrouter.ai/api/v1"

    def _client(self, cfg):
        import openai

        return openai.OpenAI(
            api_key=cfg.api_key(),
            base_url=cfg.base_url.strip() or self.BASE_URL,
            timeout=TIMEOUT_SECONDS,
            max_retries=1,
            default_headers={"X-OpenRouter-Title": "Customs Training Simulator"},
        )

    def list_models(self, cfg):
        """All model names; ``self.free`` gets those OpenRouter prices at nothing."""
        import openai

        try:
            listed = list(self._client(cfg).models.list())
        except openai.OpenAIError as exc:
            raise ProviderError(_reason(exc)) from exc
        self.free = sorted({m.id for m in listed if is_free(getattr(m, "pricing", None))})
        return sorted({m.id for m in listed})


def is_free(pricing):
    """Free only when every price OpenRouter lists is 0: per token, per request, per image and
    the rest. A model priced 0 per token but charged per request is paid; tiered prices
    (lists), variable routers (-1) and anything unreadable count as paid."""
    if not isinstance(pricing, dict) or not pricing:
        return False
    for value in pricing.values():
        try:
            if float(value) != 0:
                return False
        except (TypeError, ValueError):
            return False
    return True


CONNECTORS = {"openai": OpenAICompatible, "anthropic": Anthropic, "openrouter": OpenRouter}


def connector_for(cfg):
    try:
        return CONNECTORS[cfg.api_style]()
    except KeyError as exc:
        raise ProviderError(f"Unknown API style: {cfg.api_style}") from exc
