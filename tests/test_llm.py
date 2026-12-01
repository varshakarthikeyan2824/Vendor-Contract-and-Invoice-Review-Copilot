"""The Groq client wrapper, tested with a fake OpenAI client (no network)."""

import httpx
import pytest
from openai import BadRequestError

from app.config import settings
from app.extraction.llm import GroqChat


class FakeCompletions:
    def __init__(self, reject_json_mode=False):
        self.calls, self.reject_json_mode = [], reject_json_mode

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.reject_json_mode and "response_format" in kwargs:
            response = httpx.Response(400, request=httpx.Request("POST", "http://x"))
            raise BadRequestError("json mode not supported", response=response, body=None)
        message = type("M", (), {"content": '{"ok": true}'})()
        return type("R", (), {"choices": [type("C", (), {"message": message})()]})()


def make_chat(monkeypatch, **kw):
    monkeypatch.setattr(settings, "groq_api_key", "test-key")
    chat = GroqChat()
    chat.client = type("Client", (), {})()
    chat.client.chat = type("Chat", (), {})()
    chat.client.chat.completions = FakeCompletions(**kw)
    return chat, chat.client.chat.completions


def test_text_uses_text_model_with_json_mode(monkeypatch):
    chat, api = make_chat(monkeypatch)
    assert chat.complete([{"role": "user", "content": "x"}]) == '{"ok": true}'
    call = api.calls[0]
    assert call["model"] == settings.llm_model and call["temperature"] == 0
    assert call["response_format"] == {"type": "json_object"}


def test_vision_uses_vision_model_without_json_mode(monkeypatch):
    chat, api = make_chat(monkeypatch)
    chat.complete([{"role": "user", "content": "x"}], vision=True)
    assert api.calls[0]["model"] == settings.vision_model
    assert "response_format" not in api.calls[0]


def test_falls_back_when_model_rejects_json_mode(monkeypatch):
    chat, api = make_chat(monkeypatch, reject_json_mode=True)
    assert chat.complete([{"role": "user", "content": "x"}]) == '{"ok": true}'
    assert len(api.calls) == 2 and "response_format" not in api.calls[1]


def test_missing_key_gives_a_clear_error(monkeypatch):
    monkeypatch.setattr(settings, "groq_api_key", "")
    with pytest.raises(RuntimeError, match="GROQ_API_KEY"):
        GroqChat()
