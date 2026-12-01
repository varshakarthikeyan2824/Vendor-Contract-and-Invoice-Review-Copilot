"""Schema cleaning and the 'can we trust this extraction?' checks (no model needed)."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.extraction.quality import confidence_from, quality_issues
from app.extraction.reader import read_invoice
from app.extraction.schema import InvoiceExtraction

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = json.loads((ROOT / "golden/golden_set.json").read_text())
PDF_GOLDEN = [g for g in GOLDEN if g["file"].endswith(".pdf") and g["category"] != "incomplete"]


def from_golden(g) -> InvoiceExtraction:
    ex = g["expected_extraction"]
    keys = ("vendor", "invoice_number", "invoice_date", "department", "lines")
    keys += ("subtotal", "tax", "total")
    return InvoiceExtraction.model_validate({k: ex[k] for k in keys})


def test_numbers_with_commas_and_symbols_are_cleaned():
    ex = InvoiceExtraction.model_validate(
        {"total": "₹2,25,993.60", "subtotal": "191,520.00", "tax": ""}
    )
    assert ex.total == 225993.60 and ex.subtotal == 191520.0 and ex.tax is None


def test_blank_strings_become_none():
    ex = InvoiceExtraction.model_validate({"vendor": "  ", "invoice_number": ""})
    assert ex.vendor is None and ex.invoice_number is None


def test_bad_date_is_rejected():
    with pytest.raises(ValidationError):
        InvoiceExtraction.model_validate({"invoice_date": "last Tuesday"})


def test_unknown_department_is_rejected():
    with pytest.raises(ValidationError):
        InvoiceExtraction.model_validate({"department": "Marketing"})


@pytest.mark.parametrize("g", PDF_GOLDEN, ids=lambda g: g["file"])
def test_correct_extraction_of_a_real_pdf_has_no_issues(g):
    doc = read_invoice(ROOT / "data/invoices" / g["file"])
    assert quality_issues(from_golden(g), doc.text, doc.kind) == []


def test_values_not_on_the_page_are_caught():
    """The incomplete PDF has a blank number and total. A model that 'fills them in' is lying."""
    g = next(x for x in GOLDEN if x["category"] == "incomplete")
    doc = read_invoice(ROOT / "data/invoices" / g["file"])
    issues = quality_issues(from_golden(g), doc.text, doc.kind)
    assert "ungrounded_invoice_number" in issues and "ungrounded_total" in issues


def test_missing_fields_are_reported():
    issues = quality_issues(InvoiceExtraction(), "some text", "pdf_text")
    for f in ("vendor", "invoice_number", "invoice_date", "department", "total", "lines"):
        assert f"missing_{f}" in issues


def test_images_are_never_auto_trusted():
    g = next(x for x in GOLDEN if x["category"] == "clean")
    assert "image_source_not_verifiable" in quality_issues(from_golden(g), None, "image")


def test_low_legibility_is_an_issue():
    g = next(x for x in GOLDEN if x["category"] == "clean")
    ex = from_golden(g).model_copy(update={"legibility": "low"})
    assert "low_legibility" in quality_issues(ex, None, "pdf_text")


def test_confidence_drops_with_each_issue():
    assert confidence_from([]) == 1.0
    assert confidence_from(["a"]) == 0.7
    assert confidence_from(["a", "b", "c", "d"]) == 0.0
