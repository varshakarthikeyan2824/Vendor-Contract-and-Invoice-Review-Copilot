"""The retrieval evaluation and threshold calibration, with embeddings I control."""

import json
from pathlib import Path

import pytest

from app.auth import get_user
from app.ingestion.ingest import ingest_all
from app.rag_eval import evaluate_rag, summary

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS = json.loads((ROOT / "golden/rag_questions.json").read_text())
META = {c["ref"]: c for c in json.loads((ROOT / "data/contracts_meta.json").read_text())}
ANSWERABLE = [q for q in QUESTIONS if q["expect"]]
UNANSWERABLE = [q for q in QUESTIONS if not q["expect"]]
UNRELATED = [1.0 if i % 2 == 0 else -1.0 for i in range(384)]


def test_the_question_file_is_sound():
    assert len(ANSWERABLE) >= 12 and len(UNANSWERABLE) >= 4
    assert len({q["question"] for q in QUESTIONS}) == len(QUESTIONS)
    for q in ANSWERABLE:
        assert q["expect"]["contract"] in META
        assert q["expect"]["clause_type"] in {
            "rates",
            "payment_terms",
            "validity",
            "volume_cap",
            "other",
        }
    covered = {q["expect"]["clause_type"] for q in ANSWERABLE}
    assert covered == {"rates", "payment_terms", "validity", "volume_cap", "other"}
    departments = {META[q["expect"]["contract"]]["department"] for q in ANSWERABLE}
    assert departments == {"IT", "Facilities", "Operations"}  # every department is exercised


@pytest.fixture
def db(conn, fake_embed):
    ingest_all(conn, ROOT / "data/contracts", embed=fake_embed)
    return conn


def vector_of(db, contract, clause_type):
    row = db.execute(
        "SELECT embedding::text AS v FROM contract_chunks "
        "WHERE contract_ref = %s AND clause_type = %s ORDER BY id LIMIT 1",
        (contract, clause_type),
    ).fetchone()
    return json.loads(row["v"])


def perfect_embedder(db):
    table = {
        q["question"]: vector_of(db, q["expect"]["contract"], q["expect"]["clause_type"])
        if q["expect"]
        else UNRELATED
        for q in QUESTIONS
    }
    return table.__getitem__


def test_a_perfect_retriever_scores_perfectly_and_a_threshold_is_suggested(db):
    report = evaluate_rag(
        db, get_user(db, "controller"), QUESTIONS, embed=perfect_embedder(db), threshold=0.55
    )
    n = len(ANSWERABLE)
    a, u = report["answerable"], report["unanswerable"]
    assert a["right_clause_ranked_first"] == f"{n}/{n}" and a["right_clause_in_top_3"] == f"{n}/{n}"
    assert a["scored_above_threshold"] == f"{n}/{n}"
    assert u["correctly_not_found"] == f"{len(UNANSWERABLE)}/{len(UNANSWERABLE)}"
    assert report["scores_separate_cleanly"] is True
    assert 0.3 < report["suggested_threshold"] < 0.7
    assert report["wrong_or_missed"] == [] and report["unanswerable_but_would_answer"] == []
    assert "Suggested MIN_RELEVANCE" in summary(report)


def test_a_wrong_top_result_is_counted_and_named(db):
    embed = perfect_embedder(db)
    first = ANSWERABLE[0]
    wrong = vector_of(db, "SVC-Apex-2026", "payment_terms")  # a different contract entirely
    table = {q["question"]: embed(q["question"]) for q in QUESTIONS}
    table[first["question"]] = wrong
    report = evaluate_rag(
        db, get_user(db, "controller"), QUESTIONS, embed=table.__getitem__, threshold=0.55
    )
    n = len(ANSWERABLE)
    assert report["answerable"]["right_clause_ranked_first"] == f"{n - 1}/{n}"
    assert [m["question"] for m in report["wrong_or_missed"]] == [first["question"]]
    assert report["wrong_or_missed"][0]["got"] == ["SVC-Apex-2026, Clause 5 Payment Terms"]


def test_an_unanswerable_question_that_matches_strongly_is_exposed(db):
    embed = perfect_embedder(db)
    table = {q["question"]: embed(q["question"]) for q in QUESTIONS}
    table[UNANSWERABLE[0]["question"]] = vector_of(db, "MSA-Nimbus-2026", "payment_terms")
    report = evaluate_rag(
        db, get_user(db, "controller"), QUESTIONS, embed=table.__getitem__, threshold=0.55
    )
    u = len(UNANSWERABLE)
    assert report["unanswerable"]["correctly_not_found"] == f"{u - 1}/{u}"
    (bad,) = report["unanswerable_but_would_answer"]
    assert bad["question"] == UNANSWERABLE[0]["question"] and "Nimbus" in bad["would_cite"]
    assert report["scores_separate_cleanly"] is False and report["suggested_threshold"] is None
    assert "overlap" in summary(report)


def test_the_threshold_changes_the_not_found_decision(db):
    report = evaluate_rag(
        db, get_user(db, "controller"), QUESTIONS, embed=perfect_embedder(db), threshold=1.1
    )
    assert report["answerable"]["scored_above_threshold"] == f"0/{len(ANSWERABLE)}"


def test_the_evaluation_respects_permissions(db):
    """As an IT reviewer, questions about Facilities and Operations contracts cannot be answered."""
    report = evaluate_rag(
        db, get_user(db, "it_reviewer"), QUESTIONS, embed=perfect_embedder(db), threshold=0.55
    )
    hidden = [q for q in ANSWERABLE if META[q["expect"]["contract"]]["department"] != "IT"]
    missed = {m["question"] for m in report["wrong_or_missed"]}
    assert {q["question"] for q in hidden} <= missed
    assert all(
        "SVC-" not in c and "SUP-" not in c for m in report["wrong_or_missed"] for c in m["got"]
    )
