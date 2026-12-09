"""Shared "call the hub LLM" helper.

`inventory_extract.extract()` and `voice_command.parse_voice_items()` each
build an `Anthropic` client pointed at the local hub (`local-llm-hub` on
`:8000`, `api_key="local-dummy"`), call `messages.create()`, and concatenate
the response's text blocks into one string — near-verbatim in both. This
module factors that shared request/extraction shape into one function; the
system prompt, user text, and error translation stay with each caller.

Every request to the hub also names its caller (`hub_headers`), so the hub's
request and error rows say which feature sent it.
"""

from __future__ import annotations

import logging

from anthropic import Anthropic, APIStatusError

log = logging.getLogger(__name__)

# term-app-exempt: this public repo's own name, the caller id the hub expects
CALLER_REPO = "grocery-shopping-automation"


def hub_headers(feature: str) -> dict[str, str]:
    """Headers naming `feature` of this repo as the caller of a hub request."""
    return {"X-Client-Id": f"{CALLER_REPO}/{feature}"}


def call_hub_llm(
    *,
    feature: str,
    base_url: str,
    model: str,
    system_prompt: str,
    user_text: str,
    max_tokens: int = 4096,
    timeout: float = 90,
    max_retries: int = 2,
) -> str:
    """Call the hub LLM (Anthropic-shape) and return its concatenated text.

    Raises `anthropic.APIError` on failure, untranslated — callers wrap it in
    their own domain error type with their own message. `max_retries` is the
    SDK's (its default is 2); a caller with a hard time budget passes 0 so a
    timeout isn't silently tripled.
    """
    client = Anthropic(api_key="local-dummy", base_url=base_url, timeout=timeout,
                       max_retries=max_retries, default_headers=hub_headers(feature))
    try:
        message = client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system_prompt,
            messages=[{"role": "user", "content": user_text}],
        )
    except APIStatusError as exc:
        # The configured model is not guaranteed to be served: name who asked for what.
        log.warning("⚠️ hub refused %s: model=%s, HTTP %s", feature, model, exc.status_code)
        raise
    return "".join(
        block.text for block in message.content if getattr(block, "type", None) == "text"
    )
