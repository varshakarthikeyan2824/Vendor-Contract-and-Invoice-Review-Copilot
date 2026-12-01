"""Database test for ingestion (uses the shared fixtures in conftest.py)."""

from pathlib import Path

from app.embeddings import EMBEDDING_DIM
from app.ingestion.ingest import ingest_all

CONTRACTS = Path(__file__).resolve().parent.parent / "data/contracts"


def test_ingest_stores_contracts_and_chunks(conn, fake_embed):
    results = ingest_all(conn, CONTRACTS, embed=fake_embed)
    assert len(results) == 8
    n_chunks = sum(n for _, n in results)

    assert conn.execute("SELECT count(*) AS n FROM contracts").fetchone()["n"] == 8
    assert conn.execute("SELECT count(*) AS n FROM contract_chunks").fetchone()["n"] == n_chunks
    dims = conn.execute("SELECT DISTINCT vector_dims(embedding) AS d FROM contract_chunks")
    assert [r["d"] for r in dims] == [EMBEDDING_DIM]


def test_chunks_inherit_department_from_contract(conn, fake_embed):
    ingest_all(conn, CONTRACTS, embed=fake_embed)
    bad = conn.execute(
        """SELECT count(*) AS n FROM contract_chunks ch JOIN contracts c ON c.id = ch.contract_id
           WHERE ch.department <> c.department OR ch.vendor <> c.vendor"""
    ).fetchone()["n"]
    assert bad == 0


def test_terms_are_stored_as_json(conn, fake_embed):
    ingest_all(conn, CONTRACTS, embed=fake_embed)
    row = conn.execute(
        "SELECT terms FROM contracts WHERE contract_ref = 'SVC-GreenLeaf-2026'"
    ).fetchone()
    assert row["terms"]["volume_cap"]["quantity"] == 60
    assert row["terms"]["rates"][0]["rate"] == 4500.0


def test_running_twice_does_not_duplicate(conn, fake_embed):
    first = ingest_all(conn, CONTRACTS, embed=fake_embed)
    ingest_all(conn, CONTRACTS, embed=fake_embed)
    assert conn.execute("SELECT count(*) AS n FROM contracts").fetchone()["n"] == 8
    total = conn.execute("SELECT count(*) AS n FROM contract_chunks").fetchone()["n"]
    assert total == sum(n for _, n in first)
