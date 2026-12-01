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


@pytest.fixture
def conn():
    try:
        c = psycopg.connect(settings.database_url, row_factory=dict_row, connect_timeout=3)
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres not reachable: {exc}")
    yield c
    c.rollback()
    c.close()
