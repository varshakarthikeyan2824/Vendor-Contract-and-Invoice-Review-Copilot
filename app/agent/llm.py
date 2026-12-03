"""The model behind the assistant: one turn of a tool-calling conversation."""

import re
from dataclasses import dataclass, field
from typing import Protocol

from openai import OpenAI

from app.config import settings


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON text, exactly as the model wrote it


@dataclass
class AssistantTurn:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)


class AgentLLM(Protocol):
    def next_turn(self, messages: list[dict], tools: list[dict]) -> AssistantTurn: ...


class GroqAgentLLM:
    def __init__(self) -> None:
        if not settings.groq_api_key:
            raise RuntimeError("GROQ_API_KEY is not set. Add it to your .env file.")
        # A short timeout and few retries: a stuck model call must not hang the request.
        self.client = OpenAI(
            api_key=settings.groq_api_key,
            base_url=settings.llm_base_url,
            max_retries=2,
            timeout=30,
        )

    def next_turn(self, messages: list[dict], tools: list[dict]) -> AssistantTurn:
        response = self.client.chat.completions.create(
            model=settings.agent_model,
            messages=messages,
            tools=tools,
            tool_choice="auto",
            temperature=0,
        )
        message = response.choices[0].message
        calls = [
            ToolCall(tc.id, tc.function.name, tc.function.arguments or "{}")
            for tc in (message.tool_calls or [])
        ]
        content = re.sub(r"<think>.*?</think>", "", message.content or "", flags=re.DOTALL)
        return AssistantTurn(content.strip() or None, calls)
