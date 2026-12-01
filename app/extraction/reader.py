"""Turn an invoice file into something the model can read: text, or an image."""

import base64
import io
from dataclasses import dataclass
from pathlib import Path

import pdfplumber

MIN_TEXT_CHARS = 30  # fewer than this means the PDF is a scan with no real text layer
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}


@dataclass
class SourceDocument:
    kind: str  # "pdf_text" or "image"
    text: str | None = None
    image_b64: str | None = None
    mime: str | None = None


def _pdf_first_page_as_png(path: Path) -> bytes:
    with pdfplumber.open(path) as pdf:
        img = pdf.pages[0].to_image(resolution=150).original
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def read_invoice(path: Path) -> SourceDocument:
    suffix = path.suffix.lower()
    if suffix in IMAGE_TYPES:
        data = base64.b64encode(path.read_bytes()).decode()
        return SourceDocument("image", image_b64=data, mime=IMAGE_TYPES[suffix])
    if suffix == ".pdf":
        with pdfplumber.open(path) as pdf:
            text = "\n".join((p.extract_text() or "") for p in pdf.pages).strip()
        if len(text) >= MIN_TEXT_CHARS:
            return SourceDocument("pdf_text", text=text)
        png = base64.b64encode(_pdf_first_page_as_png(path)).decode()
        return SourceDocument("image", image_b64=png, mime="image/png")
    raise ValueError(f"Unsupported invoice file type: {path.name}")
