"""The extraction flow with a scripted fake model: retries, repairs, and review decisions."""

import json
from pathlib import Path

import pytest

from app.extraction.extractor import extract_invoice, parse_json

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = json.loads((ROOT / "golden/golden_set.json").read_text())
INVOICES = ROOT / "data/invoices"


def answer_for(g, **overrides) -> str:
    ex = g["expected_extraction"]
    keys = ("vendor", "invoice_number", "invoice_date", "department", "lines")
    keys += ("subtotal", "tax", "total")
    data = {k: ex[k] for k in keys} | {"legibility": "high"} | overrides
    return json.dumps(data)


class FakeChat:
    """Returns scripted replies in order and remembers what it was asked."""

    def __init__(self, *replies: str):
        self.replies, self.calls = list(replies), []

    def complete(self, messages, *, vision=False):
        self.calls.append({"messages": messages, "vision": vision})
        return self.replies.pop(0)


def golden(category):
    return next(g for g in GOLDEN if g["category"] == category)


def test_clean_invoice_passes_first_time():
    g = golden("clean")
    result = extract_invoice(INVOICES / g["file"], FakeChat(answer_for(g)))
    assert result.attempts == 1 and result.issues == []
    assert result.confidence == 1.0 and not result.needs_review
    assert result.extraction.total == g["expected_extraction"]["total"]


def test_invalid_json_triggers_one_repair_retry():
    g = golden("clean")
    chat = FakeChat("Sorry, here is the invoice: not json", answer_for(g))
    result = extract_invoice(INVOICES / g["file"], chat)
    assert result.attempts == 2 and not result.needs_review
    repair = chat.calls[1]["messages"][-1]["content"]  # the retry tells the model what was wrong
    assert "not valid" in repair and chat.calls[1]["messages"][-2]["role"] == "assistant"


def test_wrong_shape_triggers_repair_too():
    g = golden("clean")
    chat = FakeChat('{"department": "Marketing"}', answer_for(g))
    assert extract_invoice(INVOICES / g["file"], chat).attempts == 2


def test_gives_up_after_the_retry_and_sends_to_a_human():
    g = golden("clean")
    result = extract_invoice(INVOICES / g["file"], FakeChat("nope", "still nope"))
    assert result.extraction is None and result.needs_review
    assert result.issues == ["extraction_failed"] and result.attempts == 2 and result.error


def test_json_inside_code_fences_is_accepted():
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('Here you go: {"a": 1} Thanks') == {"a": 1}
    assert parse_json('<think>maybe {"x": 0}?</think>{"a": 1}') == {"a": 1}
    with pytest.raises(ValueError):
        parse_json("no braces here")


def test_arithmetic_errors_are_not_extraction_failures():
    """A wrong total is a finding for Step 5, so the extraction itself must be trusted."""
    g = golden("arithmetic")
    result = extract_invoice(INVOICES / g["file"], FakeChat(answer_for(g)))
    assert result.issues == [] and not result.needs_review


def test_model_that_invents_missing_values_is_caught():
    g = golden("incomplete")  # the PDF has no invoice number and no total printed
    result = extract_invoice(INVOICES / g["file"], FakeChat(answer_for(g)))
    assert result.needs_review
    assert {"ungrounded_invoice_number", "ungrounded_total"} <= set(result.issues)


def test_model_that_honestly_returns_nulls_is_sent_to_review():
    g = golden("incomplete")
    chat = FakeChat(answer_for(g, invoice_number=None, total=None))
    result = extract_invoice(INVOICES / g["file"], chat)
    assert result.needs_review
    assert {"missing_invoice_number", "missing_total"} <= set(result.issues)


def test_images_use_the_vision_model_and_are_reviewed():
    g = golden("blurry")
    chat = FakeChat(answer_for(g))
    result = extract_invoice(INVOICES / g["file"], chat)
    assert chat.calls[0]["vision"] is True
    content = chat.calls[0]["messages"][1]["content"]
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert result.needs_review and "image_source_not_verifiable" in result.issues


def test_text_invoices_use_the_text_model():
    g = golden("clean")
    chat = FakeChat(answer_for(g))
    extract_invoice(INVOICES / g["file"], chat)
    assert chat.calls[0]["vision"] is False
    assert "Invoice text:" in chat.calls[0]["messages"][1]["content"]
