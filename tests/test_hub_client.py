"""Every hub LLM call names its caller, and a refused model is logged with that name."""

import logging

import httpx
import pytest
from anthropic import APIStatusError

import src.hub_client as hub_client


def _call(monkeypatch, handler):
    """Run `call_hub_llm` through the real SDK client over a mock transport."""
    real = hub_client.Anthropic

    def build(**kwargs):
        return real(**kwargs, http_client=httpx.Client(transport=httpx.MockTransport(handler)))

    monkeypatch.setattr(hub_client, "Anthropic", build)
    return hub_client.call_hub_llm(
        feature="voice-command", base_url="http://hub:8000", model="some-model",
        system_prompt="s", user_text="u", max_retries=0,
    )


def test_request_carries_the_client_id(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["client_id"] = request.headers.get("x-client-id")
        return httpx.Response(200, json={
            "id": "m", "type": "message", "role": "assistant", "model": "some-model",
            "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
            "usage": {"input_tokens": 1, "output_tokens": 1},
        })

    assert _call(monkeypatch, handler) == "ok"
    assert seen["client_id"] == "grocery-shopping-automation/voice-command"


def test_refused_model_is_logged_with_the_feature(monkeypatch, caplog):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"type": "error", "error": {"type": "invalid_request_error", "message": "no"}})

    with caplog.at_level(logging.WARNING, logger="src.hub_client"), pytest.raises(APIStatusError):
        _call(monkeypatch, handler)
    assert [r.getMessage() for r in caplog.records if r.name == "src.hub_client"] == [
        "⚠️ hub refused voice-command: model=some-model, HTTP 400"
    ]
