"""Search behaviour: ranking, filters and citations. Uses fake vectors except where noted."""

import json
from pathlib import Path

import pytest

from app.auth import get_user
from app.ingestion.ingest import ingest_all
from app.retrieval import search_clauses, search_text

CONTRACTS = Path(__file__).resolve().parent.parent / "data/contracts"


@pytest.fixture
def db(conn, fake_embed):
    ingest_all(conn, CONTRACTS, embed=fake_embed)
    return conn


@pytest.fixture
def controller(db):
    return get_user(db, "controller")


def test_returns_top_k_best_first(db, controller, fake_embed):
    hits = search_clauses(db, controller, fake_embed(["anything"])[0], top_k=5)
    assert len(hits) == 5
    scores = [h.score for h in hits]
    assert scores == sorted(scores, reverse=True)


def test_exact_vector_ranks_first(db, controller):
    row = db.execute(
        "SELECT id, embedding::text AS emb FROM contract_chunks ORDER BY id LIMIT 1 OFFSET 10"
    ).fetchone()
    hits = search_clauses(db, controller, json.loads(row["emb"]), top_k=3)
    assert hits[0].id == row["id"]
    assert hits[0].score == pytest.approx(1.0, abs=1e-3)


def test_vendor_filter(db, controller, fake_embed):
    hits = search_clauses(
        db, controller, fake_embed(["x"])[0], vendor="Nimbus Cloud Services Pvt Ltd", top_k=20
    )
    assert len(hits) == 6  # Nimbus contract has 6 clauses
    assert {h.vendor for h in hits} == {"Nimbus Cloud Services Pvt Ltd"}


def test_clause_type_filter(db, controller, fake_embed):
    hits = search_clauses(db, controller, fake_embed(["x"])[0], clause_type="rates", top_k=20)
    assert len(hits) == 8  # one rates clause per contract
    assert {h.clause_type for h in hits} == {"rates"}


def test_citation_matches_golden_format(db, controller, fake_embed):
    (hit,) = search_clauses(
        db,
        controller,
        fake_embed(["x"])[0],
        vendor="GreenLeaf Cleaning Services",
        clause_type="rates",
        top_k=5,
    )
    assert hit.citation == "SVC-GreenLeaf-2026, Clause 4 Rates and Taxes"


@pytest.mark.parametrize("bad", [0, -1, 51])
def test_top_k_is_validated(db, controller, fake_embed, bad):
    with pytest.raises(ValueError):
        search_clauses(db, controller, fake_embed(["x"])[0], top_k=bad)


def test_plain_english_question_finds_the_cap_clause(conn):
    """Needs the real embedding model; skipped if it cannot be loaded."""
    from app.embeddings import _model, embed_passages

    try:
        _model()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"embedding model unavailable: {exc}")
    ingest_all(conn, CONTRACTS, embed=embed_passages)
    user = get_user(conn, "controller")
    hits = search_text(
        conn,
        user,
        "How many visits can be billed per month?",
        vendor="GreenLeaf Cleaning Services",
        top_k=3,
    )
    assert "volume_cap" in [h.clause_type for h in hits]
