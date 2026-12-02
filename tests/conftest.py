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


class Api:
    """Calls the API as a given user, with a scripted 'model' standing in for Groq on uploads."""

    def __init__(self, client, state: dict):
        self.client, self.state = client, state

    def upload(self, user: str, g: dict, filename: str | None = None, content: bytes | None = None):
        from tests.test_extraction import INVOICES, answer_for

        self.state["reply"] = answer_for(g)
        data = (INVOICES / g["file"]).read_bytes() if content is None else content
        files = {"file": (filename or g["file"], data)}
        return self.client.post("/invoices", files=files, headers={"X-User": user})

    def get(self, path: str, user: str | None):
        return self.client.get(path, headers={"X-User": user} if user else {})

    def decide(self, user: str, invoice_id: int, decision: str, comment: str = "Checked it"):
        body = {"decision": decision, "comment": comment}
        return self.client.post(
            f"/invoices/{invoice_id}/decision", json=body, headers={"X-User": user}
        )


@pytest.fixture
def api(conn, fake_embed, tmp_path, monkeypatch):
    """The real app, wired to the rolled-back test database and a scripted model."""
    from pathlib import Path

    from fastapi.testclient import TestClient

    from app.api.deps import get_chat, get_db
    from app.ingestion.ingest import ingest_all
    from app.main import app

    ingest_all(conn, Path(__file__).resolve().parent.parent / "data/contracts", embed=fake_embed)
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path / "uploads"))
    state = {"reply": "{}"}

    class ScriptedModel:
        def complete(self, messages, *, vision=False):
            return state["reply"]

    def db():
        yield conn

    app.dependency_overrides[get_db] = db
    app.dependency_overrides[get_chat] = lambda: ScriptedModel()
    yield Api(TestClient(app), state)
    app.dependency_overrides.clear()
