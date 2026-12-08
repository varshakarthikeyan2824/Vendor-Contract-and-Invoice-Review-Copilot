"""Contract lookup, permissions and processing against a real database (rolled back)."""

import json
from datetime import date
from pathlib import Path

import pytest

from app.auth import get_user
from app.comparison.contracts import find_contract
from app.comparison.evaluate import score
from app.comparison.process import process_all, process_invoice
from app.extraction.extractor import ExtractionResult, extract_invoice
from app.extraction.store import save_extraction
from app.ingestion.ingest import ingest_all
from tests.test_extraction import INVOICES, FakeChat, answer_for, golden

ROOT = Path(__file__).resolve().parent.parent
CONTRACTS = ROOT / "data/contracts"
GOLDEN = json.loads((ROOT / "golden/golden_set.json").read_text())
NIMBUS = "Nimbus Cloud Services Pvt Ltd"


@pytest.fixture
def db(conn, fake_embed):
    ingest_all(conn, CONTRACTS, embed=fake_embed)
    return conn


def store(conn, g, *, source_file=None, **changes) -> int:
    """Save an invoice as extraction would, optionally using a unique source filename."""
    result = extract_invoice(INVOICES / g["file"], FakeChat(answer_for(g)))
    if changes:
        ex = result.extraction.model_copy(update=changes)
        result = ExtractionResult(ex, [], 1.0, False, "pdf_text", 1)

    return save_extraction(
        conn,
        result,
        source_file or g["file"],
    )


# ---- finding the contract -------------------------------------------------------------


def test_controller_and_owning_department_can_find_a_contract(db):
    for name in ("controller", "it_reviewer"):
        c = find_contract(db, get_user(db, name), NIMBUS, date(2026, 6, 1))
        assert c.ref == "MSA-Nimbus-2026" and c.department == "IT"


def test_another_department_cannot_see_the_contract(db):
    assert find_contract(db, get_user(db, "facilities_reviewer"), NIMBUS, date(2026, 6, 1)) is None


def test_vendor_match_ignores_case_and_edge_spaces(db):
    user = get_user(db, "controller")
    assert find_contract(db, user, f"  {NIMBUS.upper()} ", date(2026, 6, 1)) is not None


@pytest.mark.parametrize(
    ("short_name", "expected_ref"),
    [
        ("Brightwave", "MSA-Brightwave-2026"),
        ("Nimbus", "MSA-Nimbus-2026"),
        ("Corelink", "MSA-Corelink-2025"),
        ("SafeGuard", "SVC-SafeGuard-2026"),
    ],
)
def test_short_vendor_names_find_the_matching_contract(db, short_name, expected_ref):
    user = get_user(db, "controller")
    contract = find_contract(db, user, short_name, date(2026, 6, 1))

    assert contract is not None
    assert contract.ref == expected_ref


def test_ambiguous_short_vendor_name_finds_nothing(db):
    db.execute(
        """INSERT INTO contracts (contract_ref, vendor, department, effective_date, expiry_date,
                                  source_file, terms)
           SELECT 'MSA-Brightwave-Alt-Test', 'Brightwave Services Ltd', department,
                  '2026-01-01', '2027-12-31', source_file, terms
           FROM contracts WHERE contract_ref = 'MSA-Brightwave-2026'"""
    )

    user = get_user(db, "controller")
    assert find_contract(db, user, "Brightwave", date(2026, 6, 1)) is None


def test_reviewer_cannot_find_another_departments_contract_by_short_name(db):
    user = get_user(db, "it_reviewer")
    assert find_contract(db, user, "GreenLeaf", date(2026, 6, 1)) is None


def test_missing_vendor_or_unknown_vendor_finds_nothing(db):
    user = get_user(db, "controller")
    assert find_contract(db, user, None, date(2026, 6, 1)) is None
    assert find_contract(db, user, "Nobody Ltd", date(2026, 6, 1)) is None


def test_clauses_come_with_citations_and_chunk_ids(db):
    c = find_contract(db, get_user(db, "controller"), NIMBUS, date(2026, 6, 1))
    rates = c.clauses["rates"]
    assert rates.citation == "MSA-Nimbus-2026, Clause 3 Rates and Taxes"
    assert rates.chunk_id and "Cloud hosting" in rates.text


def test_picks_the_contract_valid_on_the_invoice_date(db):
    db.execute(
        """INSERT INTO contracts (contract_ref, vendor, department, effective_date, expiry_date,
                                  source_file, terms)
           SELECT 'MSA-Nimbus-2027', vendor, department, '2027-01-01', '2027-12-31',
                  source_file, terms FROM contracts WHERE contract_ref = 'MSA-Nimbus-2026'"""
    )
    user = get_user(db, "controller")
    assert find_contract(db, user, NIMBUS, date(2026, 6, 1)).ref == "MSA-Nimbus-2026"
    assert find_contract(db, user, NIMBUS, date(2027, 3, 1)).ref == "MSA-Nimbus-2027"
    assert find_contract(db, user, NIMBUS, date(2030, 1, 1)).ref == "MSA-Nimbus-2027"  # latest


# ---- processing an invoice ------------------------------------------------------------


def test_duplicate_invoice_number_is_flagged(db):
    g = golden("clean")

    first = store(db, g, source_file="duplicate-original.pdf")
    process_invoice(db, get_user(db, "controller"), first)

    second = store(
        db,
        g,
        source_file="duplicate-copy.pdf",
        invoice_number=" " + g["expected_extraction"]["invoice_number"].lower() + " ",
    )

    result = process_invoice(db, get_user(db, "controller"), second)

    assert result.status == "flagged"
    assert "duplicate_invoice" in [f.type for f in result.findings]


def test_same_vendor_and_amount_within_30_days_is_flagged(db):
    g = golden("clean")
    ex = g["expected_extraction"]

    first = store(db, g, source_file="amount-original.pdf")
    process_invoice(db, get_user(db, "controller"), first)

    second = store(
        db,
        g,
        source_file="amount-copy.pdf",
        invoice_number="DIFFERENT-TEST-NUMBER",
        invoice_date=date.fromisoformat(ex["invoice_date"]).replace(
            day=date.fromisoformat(ex["invoice_date"]).day - 1
        ),
    )

    result = process_invoice(db, get_user(db, "controller"), second)

    assert result.status == "flagged"
    assert "possible_duplicate" in [f.type for f in result.findings]

def test_clean_invoice_becomes_clean_with_no_findings(db):
    inv = store(db, golden("clean"))
    result = process_invoice(db, get_user(db, "controller"), inv)
    assert result.status == "clean" and result.findings == []
    n = db.execute("SELECT count(*) AS n FROM findings WHERE invoice_id = %s", (inv,)).fetchone()
    assert n["n"] == 0
    assert (
        db.execute("SELECT status FROM invoices WHERE id = %s", (inv,)).fetchone()["status"]
        == "clean"
    )


def test_bad_invoice_is_flagged_and_the_finding_is_stored_with_its_clause(db):
    g = golden("wrong_rate")
    inv = store(db, g)
    result = process_invoice(db, get_user(db, "controller"), inv)
    assert result.status == "flagged"
    row = db.execute("SELECT * FROM findings WHERE invoice_id = %s", (inv,)).fetchone()
    assert row["finding_type"] == "wrong_rate"
    assert row["citation"] == g["expected_findings"][0]["citation"]
    assert row["chunk_id"] is not None and "per" in row["explanation"]


def test_unknown_vendor_is_flagged(db):
    inv = store(db, golden("unknown_vendor"))
    result = process_invoice(db, get_user(db, "controller"), inv)
    assert result.status == "flagged" and [f.type for f in result.findings] == ["unknown_vendor"]


def test_untrusted_extraction_goes_to_a_human_without_comparison(db):
    inv = store(db, golden("blurry"))
    result = process_invoice(db, get_user(db, "controller"), inv)
    assert result.status == "needs_human_review"
    assert [f.type for f in result.findings] == ["low_confidence"]


def test_running_twice_replaces_findings_instead_of_duplicating(db):
    inv = store(db, golden("wrong_rate"))
    user = get_user(db, "controller")
    process_invoice(db, user, inv)
    process_invoice(db, user, inv)
    n = db.execute("SELECT count(*) AS n FROM findings WHERE invoice_id = %s", (inv,)).fetchone()
    assert n["n"] == 1


def test_decided_invoices_cannot_be_reprocessed(db):
    inv = store(db, golden("clean"))
    db.execute("UPDATE invoices SET status = 'approved' WHERE id = %s", (inv,))
    with pytest.raises(ValueError):
        process_invoice(db, get_user(db, "controller"), inv)


def test_processing_is_written_to_the_audit_log(db):
    inv = store(db, golden("wrong_rate"))
    process_invoice(db, get_user(db, "controller"), inv)
    row = db.execute(
        "SELECT actor, detail FROM audit_log WHERE invoice_id = %s AND action = 'invoice_compared'",
        (inv,),
    ).fetchone()
    assert row["actor"] == "controller" and row["detail"]["findings"] == ["wrong_rate"]


# ---- permissions during processing ----------------------------------------------------


def test_reviewer_cannot_process_another_departments_invoice(db):
    g = next(x for x in GOLDEN if x["category"] == "clean" and x["department"] == "Facilities")
    inv = store(db, g)
    with pytest.raises(PermissionError):
        process_invoice(db, get_user(db, "it_reviewer"), inv)


def test_reviewer_can_process_their_own_departments_invoice(db):
    g = next(x for x in GOLDEN if x["category"] == "clean" and x["department"] == "IT")
    inv = store(db, g)
    assert process_invoice(db, get_user(db, "it_reviewer"), inv).status == "clean"


def test_a_contract_from_another_department_is_not_leaked_by_the_result(db):
    """IT invoice from a Facilities vendor, reviewed by IT: it must look like an unknown vendor."""
    g = next(x for x in GOLDEN if x["category"] == "clean" and x["department"] == "IT")
    inv = store(db, g, vendor="GreenLeaf Cleaning Services")  # a Facilities contract
    result = process_invoice(db, get_user(db, "it_reviewer"), inv)
    assert [f.type for f in result.findings] == ["unknown_vendor"]
    assert "GreenLeaf" in result.findings[0].explanation  # only the invoice's own text
    assert all("SVC-GreenLeaf" not in (f.citation or "") for f in result.findings)


def test_process_all_only_touches_the_reviewers_own_department(db):
    for g in GOLDEN:
        if g["category"] == "clean":
            store(db, g)
    results = process_all(db, get_user(db, "ops_reviewer"))
    n_ops = sum(1 for g in GOLDEN if g["category"] == "clean" and g["department"] == "Operations")
    assert len(results) == n_ops > 0


# ---- the whole golden set, end to end ---------------------------------------------------


def test_the_full_golden_set_is_judged_correctly_end_to_end(db):
    for g in GOLDEN:
        store_result = extract_invoice(INVOICES / g["file"], FakeChat(answer_for(g)))
        save_extraction(db, store_result, g["file"])
    process_all(db, get_user(db, "controller"))
    report = score(db, GOLDEN)
    assert report["status_correct"] == "37/37"
    assert report["findings_exact"] == "37/37"
    assert report["citations_correct"] == "18/18"
    assert report["false_alarms_on_clean_invoices"] == [] and report["missed_errors"] == []
    assert report["problems"] == []
