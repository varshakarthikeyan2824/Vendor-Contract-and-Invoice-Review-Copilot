"""Embedding tests. The text-building test needs no model; the vector tests skip if the
model cannot be loaded (for example, no internet on first run)."""

from pathlib import Path

import pytest

from app.embeddings import EMBEDDING_DIM, build_embedding_text
from app.ingestion.chunker import parse_contract

PDF = Path(__file__).resolve().parent.parent / "data/contracts/SVC-GreenLeaf-2026.pdf"


def test_embedding_text_carries_context():
    c = parse_contract(PDF)
    rates = next(ch for ch in c.chunks if ch.clause_type == "rates")
    text = build_embedding_text(c, rates)
    assert text.startswith("GreenLeaf Cleaning Services | SVC-GreenLeaf-2026 | Facilities")
    assert "Clause 4 Rates and Taxes" in text
    assert "Daily cleaning visit" in text


@pytest.fixture(scope="module")
def model_ready():
    from app.embeddings import _model

    try:
        _model()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"embedding model unavailable: {exc}")


def test_vectors_have_right_size(model_ready):
    from app.embeddings import embed_passages, embed_query

    vecs = embed_passages(["rates clause", "payment terms"])
    assert len(vecs) == 2 and len(vecs[0]) == EMBEDDING_DIM
    assert len(embed_query("what is the rate for cleaning?")) == EMBEDDING_DIM


def test_similar_text_scores_higher(model_ready):
    from app.embeddings import embed_passages, embed_query

    rates, payment = embed_passages(
        [
            "The Supplier shall charge only the following rates per unit.",
            "Invoices are payable within 30 days of the invoice date.",
        ]
    )
    q = embed_query("what price per unit can the vendor charge?")
    dot = lambda a, b: sum(x * y for x, y in zip(a, b, strict=True))  # noqa: E731
    assert dot(q, rates) > dot(q, payment)
