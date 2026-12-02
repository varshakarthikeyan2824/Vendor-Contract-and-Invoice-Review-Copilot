"""Human approval: who may decide, in what order, and what gets recorded."""

import json
from pathlib import Path

import pytest

from app.approvals.service import StateError, decide
from app.auth import get_user
from app.comparison.process import process_invoice
from app.config import settings
from app.ingestion.ingest import ingest_all
from tests.test_comparison_db import store

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = json.loads((ROOT / "golden/golden_set.json").read_text())


REVIEWER_OF = {
    "IT": "it_reviewer",
    "Facilities": "facilities_reviewer",
    "Operations": "ops_reviewer",
}


def pick(category, dept, big):
    return next(
        g
        for g in GOLDEN
        if g["category"] == category and g["department"] == dept and g["needs_controller"] == big
    )


SMALL_IT = pick("wrong_rate", "IT", False)  # flagged, below the threshold
BIG_IT = next(g for g in GOLDEN if g["file"].startswith("INV-1020"))  # flagged, above it
BIG_FAC = next(g for g in GOLDEN if g["file"].startswith("INV-1022"))  # Facilities, above it


@pytest.fixture
def db(conn, fake_embed):
    ingest_all(conn, ROOT / "data/contracts", embed=fake_embed)
    return conn


def flagged(db, g) -> int:
    inv = store(db, g)
    result = process_invoice(db, get_user(db, "controller"), inv)
    assert result.status == "flagged"
    return inv


def steps(db, inv) -> list[tuple]:
    rows = db.execute(
        "SELECT required_role, decision FROM approvals WHERE invoice_id = %s ORDER BY id", (inv,)
    ).fetchall()
    return [(r["required_role"], r["decision"]) for r in rows]


def status(db, inv) -> str:
    return db.execute("SELECT status FROM invoices WHERE id = %s", (inv,)).fetchone()["status"]


# ---- which steps are required ---------------------------------------------------------


def test_a_flagged_invoice_below_the_threshold_needs_only_a_reviewer(db):
    assert steps(db, flagged(db, SMALL_IT)) == [("reviewer", None)]


def test_a_flagged_invoice_above_the_threshold_also_needs_the_controller(db):
    assert steps(db, flagged(db, BIG_IT)) == [("reviewer", None), ("controller", None)]


def test_a_clean_invoice_needs_no_approval(db):
    inv = store(db, next(g for g in GOLDEN if g["category"] == "clean"))
    process_invoice(db, get_user(db, "controller"), inv)
    assert steps(db, inv) == []


def test_the_threshold_is_inclusive(db, monkeypatch):
    inv = flagged(db, SMALL_IT)
    total = float(SMALL_IT["expected_extraction"]["total"])
    controller = get_user(db, "controller")
    monkeypatch.setattr(settings, "controller_threshold", total)  # exactly equal: needs controller
    process_invoice(db, controller, inv)
    assert [r for r, _ in steps(db, inv)] == ["reviewer", "controller"]
    monkeypatch.setattr(settings, "controller_threshold", total + 0.01)  # just above: reviewer only
    process_invoice(db, controller, inv)
    assert [r for r, _ in steps(db, inv)] == ["reviewer"]


# ---- the happy paths --------------------------------------------------------------------


def test_reviewer_rejects_with_a_comment_and_it_is_recorded(db):
    inv = flagged(db, SMALL_IT)
    reviewer = get_user(db, "it_reviewer")
    result = decide(db, reviewer, inv, "rejected", "Rate does not match the contract")
    assert result.status == "rejected" and result.awaiting is None
    assert status(db, inv) == "rejected"
    row = db.execute("SELECT * FROM approvals WHERE invoice_id = %s", (inv,)).fetchone()
    assert row["decided_by"] == reviewer.id and row["decision"] == "rejected"
    assert row["comment"] == "Rate does not match the contract" and row["decided_at"]
    audit = db.execute(
        "SELECT actor, detail FROM audit_log WHERE invoice_id = %s AND action = 'invoice_rejected'",
        (inv,),
    ).fetchone()
    assert audit["actor"] == "it_reviewer"
    assert audit["detail"]["comment"] == "Rate does not match the contract"


def test_reviewer_approves_an_invoice_below_the_threshold(db):
    inv = flagged(db, SMALL_IT)
    result = decide(db, get_user(db, "it_reviewer"), inv, "approved", "Checked with the vendor")
    assert result.status == "approved" and status(db, inv) == "approved"


def test_above_the_threshold_the_controller_must_also_approve(db):
    inv = flagged(db, BIG_IT)
    first = decide(db, get_user(db, "it_reviewer"), inv, "approved", "Verified the overage")
    assert first.status == "flagged" and first.awaiting == "controller"
    assert status(db, inv) == "flagged"
    second = decide(db, get_user(db, "controller"), inv, "approved", "Approved above threshold")
    assert second.status == "approved" and second.awaiting is None
    assert steps(db, inv) == [("reviewer", "approved"), ("controller", "approved")]
    actions = db.execute(
        "SELECT action FROM audit_log WHERE invoice_id = %s AND action LIKE '%%approved' "
        "AND action <> 'invoice_compared' ORDER BY id",
        (inv,),
    ).fetchall()
    assert [a["action"] for a in actions] == ["stage_approved", "invoice_approved"]


def test_a_rejection_at_the_first_step_ends_the_process(db):
    inv = flagged(db, BIG_IT)
    decide(db, get_user(db, "it_reviewer"), inv, "rejected", "Overbilled, send back")
    assert status(db, inv) == "rejected"
    assert steps(db, inv) == [("reviewer", "rejected")]  # no controller step left hanging


def test_the_controller_can_reject_at_the_final_step(db):
    inv = flagged(db, BIG_IT)
    decide(db, get_user(db, "it_reviewer"), inv, "approved", "Looks plausible")
    result = decide(db, get_user(db, "controller"), inv, "rejected", "Amount too high")
    assert result.status == "rejected" and status(db, inv) == "rejected"


# ---- who is NOT allowed ---------------------------------------------------------------


def test_the_controller_cannot_skip_the_reviewer_step(db):
    inv = flagged(db, BIG_IT)
    with pytest.raises(PermissionError, match="needs a reviewer"):
        decide(db, get_user(db, "controller"), inv, "approved", "Skipping ahead")
    assert status(db, inv) == "flagged" and steps(db, inv)[0] == ("reviewer", None)


def test_the_reviewer_cannot_also_do_the_controller_step(db):
    inv = flagged(db, BIG_IT)
    reviewer = get_user(db, "it_reviewer")
    decide(db, reviewer, inv, "approved", "My step done")
    with pytest.raises(PermissionError, match="needs a controller"):
        decide(db, reviewer, inv, "approved", "Approving again myself")
    assert status(db, inv) == "flagged"


def test_a_reviewer_cannot_decide_another_departments_invoice(db):
    inv = flagged(db, BIG_FAC)
    with pytest.raises(PermissionError, match="own department"):
        decide(db, get_user(db, "it_reviewer"), inv, "rejected", "Not my department")
    assert status(db, inv) == "flagged"


# ---- bad input and bad state -------------------------------------------------------------


@pytest.mark.parametrize("comment", ["", "   ", "ok", None])
def test_a_real_comment_is_required(db, comment):
    inv = flagged(db, SMALL_IT)
    with pytest.raises(ValueError, match="comment"):
        decide(db, get_user(db, "it_reviewer"), inv, "approved", comment)
    assert status(db, inv) == "flagged"


def test_only_approved_or_rejected_are_valid_decisions(db):
    inv = flagged(db, SMALL_IT)
    with pytest.raises(ValueError):
        decide(db, get_user(db, "it_reviewer"), inv, "maybe", "Not sure yet")


def test_an_invoice_cannot_be_decided_twice(db):
    inv = flagged(db, SMALL_IT)
    reviewer = get_user(db, "it_reviewer")
    decide(db, reviewer, inv, "rejected", "Wrong rate")
    with pytest.raises(StateError):
        decide(db, reviewer, inv, "approved", "Changed my mind")
    assert status(db, inv) == "rejected"


def test_a_clean_invoice_has_nothing_to_decide(db):
    inv = store(db, next(g for g in GOLDEN if g["category"] == "clean" and g["department"] == "IT"))
    process_invoice(db, get_user(db, "controller"), inv)
    with pytest.raises(StateError):
        decide(db, get_user(db, "it_reviewer"), inv, "approved", "Approve a clean one")


def test_an_unknown_invoice_is_not_found(db):
    with pytest.raises(LookupError):
        decide(db, get_user(db, "controller"), 999999, "approved", "Does not exist")


def test_an_unreadable_invoice_can_be_rejected_but_never_approved(db):
    blurry = next(g for g in GOLDEN if g["category"] == "blurry")
    inv = store(db, blurry)
    process_invoice(db, get_user(db, "controller"), inv)
    assert status(db, inv) == "needs_human_review"
    reviewer = get_user(db, REVIEWER_OF[blurry["department"]])
    with pytest.raises(StateError, match="cannot be approved"):
        decide(db, reviewer, inv, "approved", "Looks fine to me")
    decide(db, reviewer, inv, "rejected", "Unreadable, ask the vendor to resend")
    assert status(db, inv) == "rejected"


# ---- reprocessing cannot undo a decision -------------------------------------------------


def test_reprocessing_an_undecided_invoice_does_not_duplicate_steps(db):
    inv = flagged(db, BIG_IT)
    process_invoice(db, get_user(db, "controller"), inv)
    assert steps(db, inv) == [("reviewer", None), ("controller", None)]


def test_reprocessing_is_refused_once_a_step_has_been_decided(db):
    inv = flagged(db, BIG_IT)
    decide(db, get_user(db, "it_reviewer"), inv, "approved", "First step done")
    with pytest.raises(StateError, match="already has decisions"):
        process_invoice(db, get_user(db, "controller"), inv)
    assert steps(db, inv)[0] == ("reviewer", "approved")
