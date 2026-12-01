"""Saving extraction results to the database (rolled back after each test)."""

import pytest

from app.extraction.extractor import extract_invoice
from app.extraction.store import save_extraction
from tests.test_extraction import INVOICES, FakeChat, answer_for, golden


def good_result(category="clean"):
    g = golden(category)
    return g, extract_invoice(INVOICES / g["file"], FakeChat(answer_for(g)))


def test_clean_extraction_is_saved_as_extracted(conn):
    g, result = good_result()
    invoice_id = save_extraction(conn, result, g["file"])
    row = conn.execute("SELECT * FROM invoices WHERE id = %s", (invoice_id,)).fetchone()
    assert row["status"] == "extracted" and row["confidence"] == 1.0
    assert row["vendor"] == g["expected_extraction"]["vendor"]
    assert float(row["total"]) == g["expected_extraction"]["total"]
    assert row["extraction"]["extracted"]["lines"][0]["unit_rate"] > 0
    assert row["department"] == g["expected_extraction"]["department"]


def test_low_confidence_is_saved_as_needs_human_review(conn):
    g, result = good_result("blurry")
    invoice_id = save_extraction(conn, result, g["file"])
    row = conn.execute("SELECT status, extraction FROM invoices WHERE id = %s", (invoice_id,))
    row = row.fetchone()
    assert row["status"] == "needs_human_review"
    assert "image_source_not_verifiable" in row["extraction"]["issues"]


def test_failed_extraction_is_still_recorded(conn):
    g = golden("clean")
    result = extract_invoice(INVOICES / g["file"], FakeChat("nope", "still nope"))
    invoice_id = save_extraction(conn, result, g["file"])
    row = conn.execute("SELECT * FROM invoices WHERE id = %s", (invoice_id,)).fetchone()
    assert row["status"] == "needs_human_review" and row["vendor"] is None
    assert row["extraction"]["issues"] == ["extraction_failed"]


def test_saving_twice_updates_instead_of_duplicating(conn):
    g, result = good_result()
    first = save_extraction(conn, result, g["file"])
    second = save_extraction(conn, result, g["file"])
    assert first == second
    n = conn.execute("SELECT count(*) AS n FROM invoices WHERE source_file = %s", (g["file"],))
    assert n.fetchone()["n"] == 1


def test_decided_invoices_are_never_overwritten(conn):
    g, result = good_result()
    invoice_id = save_extraction(conn, result, g["file"])
    conn.execute("UPDATE invoices SET status = 'approved' WHERE id = %s", (invoice_id,))
    with pytest.raises(ValueError):
        save_extraction(conn, result, g["file"])


def test_audit_log_records_the_extraction(conn):
    g, result = good_result()
    invoice_id = save_extraction(conn, result, g["file"])
    row = conn.execute(
        "SELECT actor, detail FROM audit_log "
        "WHERE invoice_id = %s AND action = 'invoice_extracted'",
        (invoice_id,),
    ).fetchone()
    assert row["actor"] == "system" and row["detail"]["status"] == "extracted"
