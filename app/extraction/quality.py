"""Decide whether an extraction can be trusted, or must go to a human.

An LLM's own 'confidence' is unreliable, so we use checks we can verify:
  1. Are the fields we need actually present?
  2. For text PDFs: do the key values really appear in the document text? (anti-hallucination)
  3. Did the model say the document was hard to read? Is the source unverifiable (an image)?

Arithmetic mistakes on the invoice are NOT extraction problems. They are findings, caught
later by the comparison step, so we never reject an invoice for adding up wrongly.
"""

import re

from app.extraction.schema import InvoiceExtraction

REQUIRED = ("vendor", "invoice_number", "invoice_date", "department", "total")
PENALTY_PER_ISSUE = 0.3


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def quality_issues(ex: InvoiceExtraction, source_text: str | None, source_kind: str) -> list[str]:
    issues = [f"missing_{f}" for f in REQUIRED if getattr(ex, f) is None]
    if not ex.lines:
        issues.append("missing_lines")
    if ex.legibility == "low":
        issues.append("low_legibility")

    if source_kind == "image":
        issues.append("image_source_not_verifiable")
    elif source_text:
        text = _flat(source_text)
        if ex.invoice_number and ex.invoice_number not in text:
            issues.append("ungrounded_invoice_number")
        if ex.vendor and ex.vendor.lower() not in text.lower():
            issues.append("ungrounded_vendor")
        if ex.total is not None and not any(
            s in text for s in (f"{ex.total:,.2f}", f"{ex.total:.2f}")
        ):
            issues.append("ungrounded_total")
    return issues


def confidence_from(issues: list[str]) -> float:
    return round(max(0.0, 1.0 - PENALTY_PER_ISSUE * len(issues)), 2)
