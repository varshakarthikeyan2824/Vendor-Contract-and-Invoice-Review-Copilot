"""The Groq tool-calling wrapper, tested with a fake client (no network)."""

from types import SimpleNamespace as NS

import pytest

from app.agent.llm import GroqAgentLLM
from app.config import settings


class FakeClient:
    def __init__(self, message):
        self.calls = []
        self.chat = NS(completions=NS(create=self._create))
        self._message = message

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return NS(choices=[NS(message=self._message)])


def make(monkeypatch, message):
    monkeypatch.setattr(settings, "groq_api_key", "test-key")
    llm = GroqAgentLLM()
    llm.client = FakeClient(message)
    return llm


def test_tool_calls_are_translated_and_the_request_is_set_up_for_tools(monkeypatch):
    message = NS(
        content=None,
        tool_calls=[NS(id="abc", function=NS(name="find_contract", arguments='{"vendor": "X"}'))],
    )
    llm = make(monkeypatch, message)
    tools = [{"type": "function", "function": {"name": "find_contract"}}]
    turn = llm.next_turn([{"role": "user", "content": "hi"}], tools)
    assert [(c.id, c.name, c.arguments) for c in turn.tool_calls] == [
        ("abc", "find_contract", '{"vendor": "X"}')
    ]
    sent = llm.client.calls[0]
    assert sent["model"] == settings.agent_model and sent["tools"] == tools
    assert sent["tool_choice"] == "auto" and sent["temperature"] == 0


def test_a_plain_reply_has_no_tool_calls_and_reasoning_tags_are_removed(monkeypatch):
    llm = make(monkeypatch, NS(content="<think>hmm {x}</think>The answer.", tool_calls=None))
    turn = llm.next_turn([], [])
    assert turn.content == "The answer." and turn.tool_calls == []


def test_a_tool_call_without_arguments_gets_an_empty_object(monkeypatch):
    message = NS(
        content="", tool_calls=[NS(id="1", function=NS(name="find_invoices", arguments=None))]
    )
    assert make(monkeypatch, message).next_turn([], []).tool_calls[0].arguments == "{}"


def test_a_missing_key_gives_a_clear_error(monkeypatch):
    monkeypatch.setattr(settings, "groq_api_key", "")
    with pytest.raises(RuntimeError, match="GROQ_API_KEY"):
        GroqAgentLLM()
