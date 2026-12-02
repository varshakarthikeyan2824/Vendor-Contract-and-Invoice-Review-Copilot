"""The model call. Groq speaks the OpenAI protocol, so the standard `openai` package works."""

from typing import Protocol

from openai import BadRequestError, OpenAI

from app.config import settings


class ChatClient(Protocol):
    def complete(self, messages: list[dict], *, vision: bool = False) -> str: ...


class GroqChat:
    def __init__(self) -> None:
        if not settings.groq_api_key:
            raise RuntimeError("GROQ_API_KEY is not set. Add it to your .env file.")
        # max_retries handles Groq rate limits (HTTP 429) with automatic backoff
        self.client = OpenAI(
            api_key=settings.groq_api_key,
            base_url=settings.llm_base_url,
            max_retries=4,
            timeout=60,
        )

    def complete(self, messages: list[dict], *, vision: bool = False) -> str:
        kwargs: dict = {
            "model": settings.vision_model if vision else settings.llm_model,
            "messages": messages,
            "temperature": 0,
        }
        if not vision:  # JSON mode for text; vision models are asked for JSON in the prompt
            kwargs["response_format"] = {"type": "json_object"}
        try:
            response = self.client.chat.completions.create(**kwargs)
        except BadRequestError:
            if "response_format" not in kwargs:
                raise
            # This model may not support JSON mode: rely on the prompt and the repair retry.
            kwargs.pop("response_format")
            response = self.client.chat.completions.create(**kwargs)
        return response.choices[0].message.content or ""
