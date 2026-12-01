"""Reading invoice files: text PDFs, images, and scanned PDFs."""

from pathlib import Path

import pytest
from PIL import Image

from app.extraction.reader import read_invoice

INVOICES = Path(__file__).resolve().parent.parent / "data/invoices"


def test_text_pdf_is_read_as_text():
    pdf = next(INVOICES.glob("*clean.pdf"))
    doc = read_invoice(pdf)
    assert doc.kind == "pdf_text" and "TAX INVOICE" in doc.text and doc.image_b64 is None


def test_png_is_read_as_image():
    doc = read_invoice(next(INVOICES.glob("*blurry.png")))
    assert doc.kind == "image" and doc.mime == "image/png" and doc.image_b64 and doc.text is None


def test_pdf_without_text_layer_falls_back_to_an_image(tmp_path):
    scanned = tmp_path / "scan.pdf"
    Image.open(next(INVOICES.glob("*blurry.png"))).convert("RGB").save(scanned)  # picture in a PDF
    doc = read_invoice(scanned)
    assert doc.kind == "image" and doc.mime == "image/png" and doc.image_b64


def test_unsupported_type_is_rejected(tmp_path):
    f = tmp_path / "invoice.docx"
    f.write_text("x")
    with pytest.raises(ValueError):
        read_invoice(f)
