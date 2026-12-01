"""Negative tests: a user must never receive clauses from a department they cannot see."""

import json
from pathlib import Path

import pytest

from app.auth import User, get_user
from app.ingestion.ingest import ingest_all
from app.retrieval import search_clauses

CONTRACTS = Path(__file__).resolve().parent.parent / "data/contracts"
REVIEWERS = {
    "it_reviewer": "IT",
    "facilities_reviewer": "Facilities",
    "ops_reviewer": "Operations",
}


@pytest.fixture
def db(conn, fake_embed):
    ingest_all(conn, CONTRACTS, embed=fake_embed)
    return conn


@pytest.mark.parametrize("name,dept", REVIEWERS.items())
def test_reviewer_only_sees_own_department(db, fake_embed, name, dept):
    user = get_user(db, name)
    hits = search_clauses(db, user, fake_embed(["anything"])[0], top_k=50)
    assert hits and {h.department for h in hits} == {dept}


@pytest.mark.parametrize("name,dept", REVIEWERS.items())
def test_a_perfect_match_in_another_department_is_invisible(db, name, dept):
    """Query with the EXACT vector of a forbidden clause: it must still not come back."""
    forbidden = db.execute(
        "SELECT id, embedding::text AS emb FROM contract_chunks WHERE department <> %s LIMIT 1",
        (dept,),
    ).fetchone()
    user = get_user(db, name)
    hits = search_clauses(db, user, json.loads(forbidden["emb"]), top_k=50)
    assert forbidden["id"] not in {h.id for h in hits}


def test_vendor_filter_cannot_cross_departments(db, fake_embed):
    user = get_user(db, "facilities_reviewer")
    hits = search_clauses(
        db, user, fake_embed(["x"])[0], vendor="Nimbus Cloud Services Pvt Ltd", top_k=50
    )
    assert hits == []  # Nimbus is an IT contract


def test_controller_sees_every_department(db, fake_embed):
    user = get_user(db, "controller")
    hits = search_clauses(db, user, fake_embed(["x"])[0], top_k=50)
    assert {h.department for h in hits} == {"IT", "Facilities", "Operations"}


def test_reviewer_without_department_fails_closed(db, fake_embed):
    broken = User(name="ghost", role="reviewer", department=None)
    with pytest.raises(PermissionError):
        search_clauses(db, broken, fake_embed(["x"])[0])


def test_unknown_user_is_rejected(db):
    with pytest.raises(PermissionError):
        get_user(db, "nobody")
