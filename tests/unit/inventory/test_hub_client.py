"""Every hub LLM call names its caller, and a refused model is logged with that name."""

import importlib
import logging

import pytest
from anthropic import APIStatusError, DefaultHttpxClient

import src.settings.log_setup as log_setup
import src.voice.hub_client as hub_client

# The SDK rejects any HTTP package but its own (`httpx` or `httpx2`, by release).
sdk_httpx = importlib.import_module(DefaultHttpxClient.__mro__[1].__module__.partition(".")[0])


def _call(monkeypatch, handler):
    """Run `call_hub_llm` through the real SDK client over a mock transport."""
    real = hub_client.Anthropic

    def build(**kwargs):
        return real(**kwargs, http_client=sdk_httpx.Client(transport=sdk_httpx.MockTransport(handler)))

    monkeypatch.setattr(hub_client, "Anthropic", build)
    return hub_client.call_hub_llm(
        feature="voice-command", base_url="http://hub:8000", model="some-model",
        system_prompt="s", user_text="u", max_retries=0,
    )


def _ok(request):
    return sdk_httpx.Response(200, json={
        "id": "m", "type": "message", "role": "assistant", "model": "some-model",
        "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
        "usage": {"input_tokens": 1, "output_tokens": 1},
    })


def test_request_carries_the_client_id(monkeypatch):
    seen = {}

    def handler(request):
        seen["client_id"] = request.headers.get("x-client-id")
        return _ok(request)

    assert _call(monkeypatch, handler) == "ok"
    assert seen["client_id"] == f"{hub_client.CALLER_REPO}/voice-command"


def test_refused_model_is_logged_with_the_feature(monkeypatch, caplog):
    def handler(request):
        return sdk_httpx.Response(400, json={"type": "error", "error": {"type": "invalid_request_error", "message": "no"}})

    with caplog.at_level(logging.WARNING, logger="src.voice.hub_client"), pytest.raises(APIStatusError):
        _call(monkeypatch, handler)
    assert [r.getMessage() for r in caplog.records if r.name == "src.voice.hub_client"] == [
        "⚠️ hub refused voice-command: model=some-model, HTTP 400"
    ]


def test_the_sdk_request_line_is_quieted(monkeypatch, caplog):
    logger = logging.getLogger(sdk_httpx.__name__)
    before = logger.level
    logger.setLevel(logging.NOTSET)
    caplog.set_level(logging.INFO)
    try:
        log_setup._suppress_known_log_noise()
        _call(monkeypatch, _ok)
    finally:
        logger.setLevel(before)
    assert [r.getMessage() for r in caplog.records if r.name == sdk_httpx.__name__] == []
