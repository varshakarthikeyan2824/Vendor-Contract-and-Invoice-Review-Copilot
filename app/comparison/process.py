"""Run the comparison for stored invoices: set the status, save findings, write the audit log."""

from dataclasses import dataclass

from psycopg import Connection
from psycopg.types.json import Jsonb

from app.approvals.service import clear_approvals, open_approvals
from app.auth import User, visible_department
from app.comparison.contracts import find_contract
from app.comparison.engine import (
    ClauseRef,
    Finding,
    compare_with_evidence,
    low_confidence_finding,
    unknown_vendor_finding,
)
from app.extraction.schema import InvoiceExtraction

PROCESSABLE = ("extracted", "needs_human_review", "clean", "flagged")

def _normalize_invoice_number(value: str | None) -> str:
    """Normalize invoice numbers for exact comparisons."""
    if not value:
        return ""
    return value.casefold().replace(" ", "").replace("-", "")


def find_duplicate_findings(
    conn: Connection,
    user: User,
    invoice_id: int,
    vendor: str | None,
    invoice_number: str | None,
    invoice_date,
    total,
) -> list[Finding]:
    """Find exact invoice-number matches and possible amount/date duplicates."""
    if not vendor:
        return []

    sql = """
        SELECT id, invoice_number, invoice_date, total, department
        FROM invoices
        WHERE id != %s
          AND LOWER(BTRIM(vendor)) = LOWER(BTRIM(%s))
          AND status IN ('clean', 'flagged')
    """
    params: list = [invoice_id, vendor]

    allowed = visible_department(user)
    if allowed is not None:
        sql += " AND department = %s"
        params.append(allowed)

    sql += " ORDER BY id"

    candidates = conn.execute(sql, params).fetchall()
    findings = []

    current_number = _normalize_invoice_number(invoice_number)

    # Rule 1: exact normalized invoice-number match.
    if current_number:
        for candidate in candidates:
            if _normalize_invoice_number(candidate["invoice_number"]) == current_number:
                findings.append(
                    Finding(
                        type="duplicate_invoice",
                        explanation=(
                            f"Invoice number matches previously processed invoice "
                            f"#{candidate['id']} from the same vendor."
                        ),
                        expected="A unique invoice number",
                        actual=invoice_number,
                    )
                )
                break

    # Rule 2: same vendor and amount within 30 days.
    if total is not None and invoice_date is not None:
        for candidate in candidates:
            if (
                candidate["total"] is not None
                and candidate["total"] == total
                and candidate["invoice_date"] is not None
                and abs((candidate["invoice_date"] - invoice_date).days) <= 30
                and _normalize_invoice_number(candidate["invoice_number"]) != current_number
            ):
                findings.append(
                    Finding(
                        type="possible_duplicate",
                        explanation=(
                            f"Same vendor and invoice amount as previously processed "
                            f"invoice #{candidate['id']}, dated {candidate['invoice_date']}. "
                            "Please verify whether this is a duplicate."
                        ),
                        expected="A unique invoice transaction",
                        actual=f"Amount {total}",
                    )
                )
                break

    return findings

@dataclass
class ProcessResult:
    invoice_id: int
    invoice_number: str | None
    status: str
    findings: list[Finding]
    checked_clauses: list[ClauseRef]

def process_invoice(conn: Connection, user: User, invoice_id: int) -> ProcessResult:
    row = conn.execute(
        "SELECT id, invoice_number, status, department, total, extraction " \
        "FROM invoices WHERE id = %s",
        (invoice_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"Invoice {invoice_id} not found")

    allowed = visible_department(user)
    if allowed is not None and row["department"] != allowed:
        raise PermissionError(f"{user.name} may not process invoices from other departments")
    if row["status"] not in PROCESSABLE:
        raise ValueError(f"Invoice {invoice_id} is already {row['status']}; it cannot be rerun")

    payload = row["extraction"] or {}
    extracted = payload.get("extracted")
    trusted = row["status"] != "needs_human_review" and extracted is not None

    checked_clauses: list[ClauseRef] = []

    if not trusted:
        findings = [low_confidence_finding(payload.get("issues", []))]
        status = "needs_human_review"
    else:
        ex = InvoiceExtraction.model_validate(extracted)
        contract = find_contract(conn, user, ex.vendor, ex.invoice_date)

        if contract is None:
            findings = [unknown_vendor_finding(ex.vendor)]
        else:
            comparison = compare_with_evidence(ex, contract)
            findings = comparison.findings
            checked_clauses = comparison.checked_clauses

        findings.extend(
            find_duplicate_findings(
                conn,
                user,
                invoice_id,
                ex.vendor,
                ex.invoice_number,
                ex.invoice_date,
                ex.total,
            )
        )

        status = "flagged" if findings else "clean"
    conn.execute("DELETE FROM findings WHERE invoice_id = %s", (invoice_id,))
    for f in findings:
        conn.execute(
            """INSERT INTO findings
                   (invoice_id, finding_type, explanation, expected, actual, chunk_id, citation)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (invoice_id, f.type, f.explanation, f.expected, f.actual, f.chunk_id, f.citation),
        )
    conn.execute("UPDATE invoices SET status = %s WHERE id = %s", (status, invoice_id))
    if status == "clean":
        clear_approvals(conn, invoice_id)
    else:  # flagged or needs_human_review: a person must decide
        total = float(row["total"]) if row["total"] is not None else None
        open_approvals(conn, invoice_id, total, status)
    conn.execute(
        "INSERT INTO audit_log (actor, action, invoice_id, detail) VALUES (%s, %s, %s, %s)",
        (
            user.name,
            "invoice_compared",
            invoice_id,
            Jsonb({"status": status, "findings": [f.type for f in findings]}),
        ),
    )
    return ProcessResult(
        invoice_id=invoice_id,
        invoice_number=row["invoice_number"],
        status=status,
        findings=findings,
        checked_clauses=checked_clauses,
    )

def process_all(conn: Connection, user: User) -> list[ProcessResult]:
    """Process every invoice this user is allowed to see."""
    sql = "SELECT id FROM invoices WHERE status = ANY(%s)"
    params: list = [list(PROCESSABLE)]
    department = visible_department(user)
    if department is not None:
        sql += " AND department = %s"
        params.append(department)
    ids = [r["id"] for r in conn.execute(sql + " ORDER BY id", params).fetchall()]
    return [process_invoice(conn, user, i) for i in ids]
