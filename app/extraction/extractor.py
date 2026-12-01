"""Extract structured data from an invoice: read, ask the model, validate, repair, score."""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError

from app.config import settings
from app.extraction.llm import ChatClient
from app.extraction.quality import confidence_from, quality_issues
from app.extraction.reader import SourceDocument, read_invoice
from app.extraction.schema import InvoiceExtraction

MAX_ATTEMPTS = 2  # first try + one repair retry

SYSTEM_PROMPT = """You extract data from vendor invoices.
Reply with ONE JSON object and nothing else.

Schema:
{
  "vendor": string or null,
  "invoice_number": string or null,
  "invoice_date": "YYYY-MM-DD" or null,
  "department": "IT" or "Facilities" or "Operations" or null,
  "lines": [{"description": string, "quantity": number, "unit": string or null,
             "unit_rate": number, "amount": number}],
  "subtotal": number or null,
  "tax": number or null,
  "total": number or null,
  "legibility": "high" or "medium" or "low"
}

Rules:
- Copy every value EXACTLY as printed. Never correct, recalculate or "fix" any number,
  even if the arithmetic looks wrong. Errors are checked elsewhere.
- If a value is missing, blank or unreadable, use null. Never guess or compute a missing value.
- Numbers are plain numbers: no currency symbols and no thousands separators.
- "department" comes from the Cost Centre or Bill To line.
- "legibility" is how clearly you could read the document."""


@dataclass
class ExtractionResult:
    extraction: InvoiceExtraction | None
    issues: list[str] = field(default_factory=list)
    confidence: float = 0.0
    needs_review: bool = True
    source_kind: str = ""
    attempts: int = 0
    error: str | None = None


def build_messages(doc: SourceDocument) -> list[dict]:
    if doc.kind == "image":
        user: str | list = [
            {"type": "text", "text": "Extract the invoice in this image. Reply with JSON only."},
            {"type": "image_url", "image_url": {"url": f"data:{doc.mime};base64,{doc.image_b64}"}},
        ]
    else:
        user = f"Invoice text:\n\n{doc.text}"
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


def parse_json(raw: str) -> dict:
    """Tolerate models that wrap JSON in code fences or add a sentence around it."""
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL)  # reasoning models
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip())
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("No JSON object found in the reply")
    return json.loads(text[start : end + 1])


def _repair_prompt(error: Exception) -> str:
    return (
        "Your reply was not valid. Problem:\n"
        f"{str(error)[:800]}\n\n"
        "Reply again with ONLY the corrected JSON object, following the schema exactly."
    )


def extract_invoice(path: Path, chat: ChatClient | None = None) -> ExtractionResult:
    if chat is None:
        from app.extraction.llm import GroqChat

        chat = GroqChat()

    doc = read_invoice(path)
    messages = build_messages(doc)
    extraction: InvoiceExtraction | None = None
    last_error: Exception | None = None
    attempts = 0

    for attempts in range(1, MAX_ATTEMPTS + 1):  # noqa: B007
        raw = chat.complete(messages, vision=doc.kind == "image")
        try:
            extraction = InvoiceExtraction.model_validate(parse_json(raw))
            break
        except (ValueError, ValidationError) as exc:  # bad JSON or wrong shape
            last_error = exc
            messages = [
                *messages,
                {"role": "assistant", "content": raw},
                {"role": "user", "content": _repair_prompt(exc)},
            ]

    if extraction is None:
        return ExtractionResult(
            extraction=None,
            issues=["extraction_failed"],
            confidence=0.0,
            needs_review=True,
            source_kind=doc.kind,
            attempts=attempts,
            error=str(last_error)[:500],
        )

    issues = quality_issues(extraction, doc.text, doc.kind)
    confidence = confidence_from(issues)
    return ExtractionResult(
        extraction=extraction,
        issues=issues,
        confidence=confidence,
        needs_review=confidence < settings.min_confidence,
        source_kind=doc.kind,
        attempts=attempts,
    )
