"""Shared fixtures: a database connection that is always rolled back, and fake embeddings."""

import hashlib

import psycopg
import pytest
from psycopg.rows import dict_row

from app.config import settings
from app.embeddings import EMBEDDING_DIM


def _fake_embed(texts: list[str]) -> list[list[float]]:
    out = []
    for t in texts:
        digest = hashlib.sha256(t.encode()).digest()
        out.append([digest[i % len(digest)] / 255 for i in range(EMBEDDING_DIM)])
    return out


@pytest.fixture
def fake_embed():
    return _fake_embed


# Tests start from empty tables so they never depend on (or disturb) your real data.
# The users table is kept: it holds the seeded reviewers and controller.
EMPTY_TABLES = "TRUNCATE audit_log, approvals, findings, invoices, contract_chunks, contracts"


def _refuse_commit():
    raise AssertionError("Tests must never commit: they empty the tables inside a transaction")


@pytest.fixture
def conn():
    try:
        c = psycopg.connect(settings.database_url, row_factory=dict_row, connect_timeout=3)
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres not reachable: {exc}")
    c.commit = _refuse_commit  # safety: the emptying below must always be rolled back
    c.execute(EMPTY_TABLES)
    yield c
    c.rollback()  # undoes the emptying, so your real data is untouched
    c.close()